import errno
import hmac
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from app.config import Settings
from app.reservations import ReservationError, ReservationStore


def configure_logger(log_file: Path) -> logging.Logger:
    logger = logging.getLogger("reservation_service")
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] pid=%(process)d %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except PermissionError as exc:
        logger.warning(
            "Unable to open log file %s (%s); continuing with stderr logging only.",
            log_file,
            exc,
        )

    return logger


def make_handler(store: ReservationStore, settings: Settings, logger: logging.Logger):
    class ReservationHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            logger.info("http %s - %s", self.address_string(), format % args)

        def respond(
            self,
            status: int,
            payload: dict | list,
            headers: Optional[dict[str, str]] = None,
        ) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def require_admin(self) -> bool:
            expected_token = settings.admin_token
            if not expected_token:
                self.respond(503, {"error": "Reservation management is not configured."})
                return False

            authorization = self.headers.get("Authorization", "")
            scheme, separator, supplied_token = authorization.partition(" ")
            if (
                not separator
                or scheme.lower() != "bearer"
                or not hmac.compare_digest(
                    supplied_token.encode("utf-8"), expected_token.encode("utf-8")
                )
            ):
                self.respond(
                    401,
                    {"error": "Authentication required."},
                    headers={"WWW-Authenticate": "Bearer"},
                )
                return False
            return True

        def read_json_body(self) -> dict:
            length_header = self.headers.get("Content-Length")
            if not length_header:
                return {}
            try:
                length = int(length_header)
            except ValueError:
                raise ReservationError("Invalid Content-Length header.")
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ReservationError("Malformed JSON request body.") from exc
            if not isinstance(data, dict):
                raise ReservationError("JSON payload must be an object.")
            return data

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            try:
                if parsed.path == "/health":
                    self.respond(
                        200,
                        {
                            "status": "ok",
                            "service": "restaurant-reservation-service",
                            "pid": os.getpid(),
                            "bind": f"{settings.host}:{settings.port}",
                            "data_file": str(settings.data_file),
                            "log_file": str(settings.log_file),
                            "rules": {
                                "max_party_size": settings.max_party_size,
                                "cancellation_cutoff_hours": settings.cancellation_cutoff_hours,
                                "late_cancel_fee_per_guest": settings.late_cancel_fee_per_guest,
                            },
                        },
                    )
                    return

                if parsed.path == "/availability":
                    date_str = query.get("date", [""])[0]
                    slot_str = query.get("slot", [""])[0]
                    raw_party_size = query.get("party_size", [""])[0]
                    try:
                        party_size = int(raw_party_size)
                    except ValueError:
                        raise ReservationError("Query parameter 'party_size' must be an integer.")
                    result = store.check_availability(date_str, slot_str, party_size)
                    self.respond(200, result)
                    return

                if parsed.path == "/reservations":
                    if not self.require_admin():
                        return
                    date_str = query.get("date", [None])[0]
                    status = query.get("status", [None])[0]
                    items = store.list_reservations(date_str=date_str, status=status)
                    self.respond(200, {"reservations": items, "count": len(items)})
                    return

                self.respond(404, {"error": "Endpoint not found."})
            except ReservationError as exc:
                self.respond(exc.status_code, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/reservations":
                    payload = self.read_json_body()
                    record = store.create_reservation(
                        guest_name=payload.get("guest_name", ""),
                        party_size=payload.get("party_size"),
                        date_str=payload.get("date", ""),
                        slot_str=payload.get("slot", ""),
                    )
                    logger.info(
                        "reservation_created id=%s table=%s party_size=%s date=%s slot=%s",
                        record["id"],
                        record["table_id"],
                        record["party_size"],
                        record["date"],
                        record["slot"],
                    )
                    self.respond(201, record)
                    return

                parts = [part for part in parsed.path.split("/") if part]
                if len(parts) == 3 and parts[0] == "reservations" and parts[2] == "cancel":
                    if not self.require_admin():
                        return
                    record = store.cancel_reservation(parts[1])
                    logger.info(
                        "reservation_cancelled id=%s status=%s fee=%.2f",
                        record["id"],
                        record["status"],
                        record["cancellation_fee"],
                    )
                    self.respond(200, record)
                    return

                self.respond(404, {"error": "Endpoint not found."})
            except ReservationError as exc:
                logger.warning("request_rejected path=%s reason=%s", parsed.path, exc)
                self.respond(exc.status_code, {"error": str(exc)})

    return ReservationHandler


def build_server(
    settings: Settings,
    logger: Optional[logging.Logger] = None,
    allow_reuse_address: bool = False,
) -> ThreadingHTTPServer:
    """Create and bind the HTTP server, logging explicit port-bind diagnostics."""
    active_logger = logger or configure_logger(settings.log_file)
    store = ReservationStore(
        data_file=settings.data_file,
        max_party_size=settings.max_party_size,
        cancellation_cutoff_hours=settings.cancellation_cutoff_hours,
        late_cancel_fee_per_guest=settings.late_cancel_fee_per_guest,
    )
    handler = make_handler(store, settings, active_logger)

    class ConfiguredHTTPServer(ThreadingHTTPServer):
        # Keep SO_REUSEADDR disabled when explicitly testing bind conflicts on Windows/Linux,
        # or configurable via parameter.
        allow_reuse_address = False

    ConfiguredHTTPServer.allow_reuse_address = allow_reuse_address

    active_logger.info(
        "Attempting to bind reservation service on %s:%s",
        settings.host,
        settings.port,
    )
    try:
        server = ConfiguredHTTPServer((settings.host, settings.port), handler)
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, 10048):
            active_logger.error(
                "BIND_FAILED EADDRINUSE: Port %s on %s is already in use (%s). "
                "Inspect listening sockets with `ss -tulpn` / `lsof -i :%s` (Linux) or `netstat -ano` (Windows/Git Bash).",
                settings.port,
                settings.host,
                exc,
                settings.port,
            )
        elif exc.errno in (errno.EACCES, 10013):
            active_logger.error(
                "BIND_FAILED EACCES: Insufficient privileges to bind %s:%s (%s). "
                "Use an unprivileged port (>=1024) or grant CAP_NET_BIND_SERVICE.",
                settings.host,
                settings.port,
                exc,
            )
        else:
            active_logger.error(
                "BIND_FAILED errno=%s: Could not bind %s:%s (%s).",
                exc.errno,
                settings.host,
                settings.port,
                exc,
            )
        raise

    active_logger.info(
        "Reservation service listening on http://%s:%s (max_party_size=%s, cutoff_hours=%s)",
        settings.host,
        settings.port,
        settings.max_party_size,
        settings.cancellation_cutoff_hours,
    )
    return server


def main() -> int:
    settings = Settings.from_env()
    logger = configure_logger(settings.log_file)
    try:
        server = build_server(settings, logger=logger)
    except (OSError, ReservationError):
        return 1

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down reservation service.")
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
