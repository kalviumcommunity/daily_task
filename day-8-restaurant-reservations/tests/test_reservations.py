from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import socket
import tempfile
import unittest

from app.config import Settings
from app.reservations import (
    ConflictError,
    NotFoundError,
    ReservationStore,
    ValidationError,
)
from app.server import build_server, configure_logger, make_handler


class _FakeSocket:
    """In-memory socket wrapper to exercise ReservationHandler without TCP connect."""

    def __init__(self, raw_request: bytes) -> None:
        self._rfile = BytesIO(raw_request)
        self._wfile = BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        if "r" in mode:
            return self._rfile
        return self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def close(self) -> None:
        pass

    @property
    def raw_response(self) -> bytes:
        return self._wfile.getvalue()


def invoke_handler(
    handler_cls,
    method: str,
    path: str,
    body: dict | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict]:
    payload = json.dumps(body).encode("utf-8") if body is not None else b""
    request_headers = [
        f"{method} {path} HTTP/1.1",
        "Host: 127.0.0.1:8085",
    ]
    if body is not None:
        request_headers.append("Content-Type: application/json")
        request_headers.append(f"Content-Length: {len(payload)}")
    if extra_headers:
        request_headers.extend(
            f"{name}: {value}" for name, value in extra_headers.items()
        )
    raw_request = ("\r\n".join(request_headers) + "\r\n\r\n").encode("utf-8") + payload
    sock = _FakeSocket(raw_request)
    handler_cls(sock, ("127.0.0.1", 50000), None)
    raw_response = sock.raw_response.decode("utf-8")
    head, _, resp_body = raw_response.partition("\r\n\r\n")
    status_line = head.splitlines()[0]
    status_code = int(status_line.split(" ", 2)[1])
    return status_code, json.loads(resp_body)


class ReservationDomainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.data_file = Path(self.tmpdir.name) / "reservations.json"
        self.now = datetime(2026, 12, 2, 15, 0, 0)
        self.store = ReservationStore(
            data_file=self.data_file,
            max_party_size=8,
            cancellation_cutoff_hours=2.0,
            late_cancel_fee_per_guest=15.0,
            clock=lambda: self.now,
        )

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_party_size_validation(self) -> None:
        for invalid in (0, -2, 9, "4", True):
            with self.subTest(party_size=invalid):
                with self.assertRaises(ValidationError):
                    self.store.check_availability("2026-12-02", "19:00", invalid)  # type: ignore[arg-type]

    def test_best_fit_allocation_and_conflict(self) -> None:
        first = self.store.create_reservation("Asha", 2, "2026-12-02", "19:00")
        second = self.store.create_reservation("Rohan", 2, "2026-12-02", "19:00")
        third = self.store.create_reservation("Meera", 2, "2026-12-02", "19:00")

        self.assertEqual(first["table_id"], "T1")
        self.assertEqual(second["table_id"], "T2")
        self.assertEqual(third["table_id"], "T3")

        self.store.create_reservation("Large Group", 8, "2026-12-02", "19:00")
        self.store.create_reservation("Six Group", 6, "2026-12-02", "19:00")
        self.store.create_reservation("Four Group", 4, "2026-12-02", "19:00")

        availability = self.store.check_availability("2026-12-02", "19:00", 2)
        self.assertFalse(availability["available"])
        with self.assertRaises(ConflictError):
            self.store.create_reservation("Late Guest", 2, "2026-12-02", "19:00")

    def test_free_and_late_cancellation_rules(self) -> None:
        early_booking = self.store.create_reservation("Kavita", 4, "2026-12-02", "19:00")
        cancelled = self.store.cancel_reservation(early_booking["id"])
        self.assertEqual(cancelled["status"], "cancelled_free")
        self.assertEqual(cancelled["cancellation_fee"], 0.0)

        rebooked = self.store.create_reservation("Vikram", 4, "2026-12-02", "19:00")
        self.assertEqual(rebooked["table_id"], "T3")

        self.now = datetime(2026, 12, 2, 17, 45, 0)
        late_cancelled = self.store.cancel_reservation(rebooked["id"])
        self.assertEqual(late_cancelled["status"], "cancelled_late")
        self.assertEqual(late_cancelled["cancellation_fee"], 60.0)

        with self.assertRaises(ConflictError):
            self.store.cancel_reservation(rebooked["id"])

    def test_cannot_cancel_past_or_missing_reservation(self) -> None:
        booking = self.store.create_reservation("Neha", 2, "2026-12-02", "17:30")
        self.now = datetime(2026, 12, 2, 17, 30, 0)
        with self.assertRaises(ConflictError):
            self.store.cancel_reservation(booking["id"])
        with self.assertRaises(NotFoundError):
            self.store.cancel_reservation("doesnotexist")


class ServerAndPortConflictTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_port_bind_conflict_logs_and_recovers(self) -> None:
        blocker = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        conflict_port = blocker.getsockname()[1]

        log_file = self.root / "logs" / "reservation.log"
        data_file = self.root / "data" / "reservations.json"
        settings = Settings(
            host="127.0.0.1",
            port=conflict_port,
            data_file=data_file,
            log_file=log_file,
            max_party_size=8,
            cancellation_cutoff_hours=2.0,
            late_cancel_fee_per_guest=15.0,
        )
        logger = configure_logger(log_file)

        try:
            with self.assertRaises(OSError):
                build_server(settings, logger=logger, allow_reuse_address=False)
            log_contents = log_file.read_text(encoding="utf-8")
            self.assertIn("BIND_FAILED EADDRINUSE", log_contents)
        finally:
            blocker.close()

        server = build_server(settings, logger=logger, allow_reuse_address=True)
        try:
            self.assertEqual(server.server_address[1], conflict_port)
        finally:
            server.server_close()
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)

    def test_http_endpoints_end_to_end(self) -> None:
        log_file = self.root / "logs" / "reservation.log"
        data_file = self.root / "data" / "reservations.json"
        settings = Settings(
            host="127.0.0.1",
            port=8085,
            data_file=data_file,
            log_file=log_file,
            max_party_size=8,
            cancellation_cutoff_hours=2.0,
            late_cancel_fee_per_guest=15.0,
            admin_token="test-admin-token",
        )
        logger = configure_logger(log_file)
        store = ReservationStore(
            data_file=data_file,
            max_party_size=8,
            cancellation_cutoff_hours=2.0,
            late_cancel_fee_per_guest=15.0,
            clock=lambda: datetime(2099, 12, 31, 10, 0, 0),
        )
        handler_cls = make_handler(store, settings, logger)

        try:
            status, health = invoke_handler(handler_cls, "GET", "/health")
            self.assertEqual(status, 200)
            self.assertEqual(health["status"], "ok")

            status, avail = invoke_handler(
                handler_cls,
                "GET",
                "/availability?date=2099-12-31&slot=19:00&party_size=4",
            )
            self.assertEqual(status, 200)
            self.assertTrue(avail["available"])
            self.assertEqual(avail["recommended_table"], "T3")

            status, created = invoke_handler(
                handler_cls,
                "POST",
                "/reservations",
                {
                    "guest_name": "Vishwajeet",
                    "party_size": 4,
                    "date": "2099-12-31",
                    "slot": "19:00",
                },
            )
            self.assertEqual(status, 201)
            self.assertEqual(created["table_id"], "T3")

            status, unauthorized = invoke_handler(handler_cls, "GET", "/reservations")
            self.assertEqual(status, 401)
            self.assertEqual(unauthorized["error"], "Authentication required.")

            status, unauthorized = invoke_handler(
                handler_cls,
                "GET",
                "/reservations",
                extra_headers={"Authorization": "Bearer incorrect-token"},
            )
            self.assertEqual(status, 401)

            no_token_settings = Settings(
                host="127.0.0.1",
                port=8085,
                data_file=data_file,
                log_file=log_file,
                max_party_size=8,
                cancellation_cutoff_hours=2.0,
                late_cancel_fee_per_guest=15.0,
            )
            no_token_handler = make_handler(store, no_token_settings, logger)
            status, unavailable = invoke_handler(
                no_token_handler, "GET", "/reservations"
            )
            self.assertEqual(status, 503)
            self.assertIn("not configured", unavailable["error"])

            status, unauthorized = invoke_handler(
                handler_cls, "POST", f"/reservations/{created['id']}/cancel"
            )
            self.assertEqual(status, 401)
            self.assertEqual(store.list_reservations()[0]["status"], "confirmed")

            admin_headers = {"Authorization": "Bearer test-admin-token"}
            status, listed = invoke_handler(
                handler_cls, "GET", "/reservations", extra_headers=admin_headers
            )
            self.assertEqual(status, 200)
            self.assertEqual(listed["count"], 1)

            status, bad = invoke_handler(
                handler_cls,
                "POST",
                "/reservations",
                {
                    "guest_name": "Big Party",
                    "party_size": 12,
                    "date": "2099-12-31",
                    "slot": "19:00",
                },
            )
            self.assertEqual(status, 400)
            self.assertIn("error", bad)

            status, cancelled = invoke_handler(
                handler_cls,
                "POST",
                f"/reservations/{created['id']}/cancel",
                extra_headers=admin_headers,
            )
            self.assertEqual(status, 200)
            self.assertEqual(cancelled["status"], "cancelled_free")
        finally:
            for handler in list(logger.handlers):
                handler.close()
                logger.removeHandler(handler)


if __name__ == "__main__":
    unittest.main()
