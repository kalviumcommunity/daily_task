from io import BytesIO
import json
import logging

from app.finance import FinanceTracker
from app.realtime import EventHub
from app.server import ServerConfig, make_handler


class _FakeSocket:
    def __init__(self, raw_request: bytes) -> None:
        self._rfile = BytesIO(raw_request)
        self._wfile = BytesIO()

    def makefile(self, mode: str, *args, **kwargs):
        return self._rfile if "r" in mode else self._wfile

    def sendall(self, data: bytes) -> None:
        self._wfile.write(data)

    def close(self) -> None:
        pass

    @property
    def raw_response(self) -> bytes:
        return self._wfile.getvalue()


def invoke_http(
    handler_cls,
    method: str,
    path: str,
    body: dict | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], dict | None]:
    payload = json.dumps(body).encode("utf-8") if body is not None else b""
    lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1:8090"]
    if extra_headers:
        for key, value in extra_headers.items():
            lines.append(f"{key}: {value}")
    if body is not None:
        lines.append("Content-Type: application/json")
        lines.append(f"Content-Length: {len(payload)}")
    raw_request = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + payload
    sock = _FakeSocket(raw_request)
    handler_cls(sock, ("127.0.0.1", 52000), None)

    head, _, resp_body = sock.raw_response.decode("utf-8").partition("\r\n\r\n")
    head_lines = head.splitlines()
    status_code = int(head_lines[0].split(" ", 2)[1])
    headers: dict[str, str] = {}
    for line in head_lines[1:]:
        name, _, val = line.partition(": ")
        headers[name.lower()] = val
    parsed_body = json.loads(resp_body) if resp_body.strip() else None
    return status_code, headers, parsed_body


def test_expense_categorization_and_monthly_budget_alerts() -> None:
    tracker = FinanceTracker()
    handler = make_handler(
        tracker,
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="http://localhost:5173"),
        logging.getLogger("test_finance"),
    )

    # $420.00 at Trader Joe's => auto-categorized as groceries (84% of $500 => warning)
    status, _, first = invoke_http(
        handler,
        "POST",
        "/expenses",
        {"description": "Trader Joe's weekly groceries", "amount_cents": 42000, "date": "2026-12-03"},
    )
    assert status == 201
    assert first is not None
    assert first["expense"]["category"] == "groceries"
    assert first["budget_status"]["alert_level"] == "warning"

    # Another $105.00 pushes groceries to $525.00 / $500.00 => exceeded
    status, _, second = invoke_http(
        handler,
        "POST",
        "/expenses",
        {"description": "Whole Foods produce", "amount_cents": 10500, "date": "2026-12-04"},
    )
    assert status == 201
    assert second is not None
    assert second["budget_status"]["alert_level"] == "exceeded"

    # GET /budgets?month=2026-12 reflects the exceeded alert
    status, _, budgets = invoke_http(handler, "GET", "/budgets?month=2026-12")
    assert status == 200
    assert budgets is not None
    assert any(
        alert["category"] == "groceries" and alert["alert_level"] == "exceeded"
        for alert in budgets["alerts"]
    )


def test_cors_preflight_failure_and_fix() -> None:
    tracker = FinanceTracker()
    logger = logging.getLogger("test_cors")

    # Misconfigured origin (expects :3000 while browser frontend runs on :5173)
    broken_handler = make_handler(
        tracker,
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="http://localhost:3000"),
        logger,
    )
    status, headers, payload = invoke_http(
        broken_handler,
        "OPTIONS",
        "/expenses",
        extra_headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert status == 403
    assert "access-control-allow-origin" not in headers
    assert payload is not None
    assert payload["origin"] == "http://localhost:5173"

    # Fixed origin allows preflight (204) and returns ACAO on subsequent POST
    fixed_handler = make_handler(
        tracker,
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="http://localhost:5173"),
        logger,
    )
    status, headers, _ = invoke_http(
        fixed_handler,
        "OPTIONS",
        "/expenses",
        extra_headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    assert status == 204
    assert headers.get("access-control-allow-origin") == "http://localhost:5173"

    status, headers, created = invoke_http(
        fixed_handler,
        "POST",
        "/expenses",
        {"description": "ConEd Electric bill", "amount_cents": 9500, "date": "2026-12-03"},
        extra_headers={"Origin": "http://localhost:5173"},
    )
    assert status == 201
    assert headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert created is not None
    assert created["expense"]["category"] == "utilities"


def test_validation_errors_and_budget_update() -> None:
    tracker = FinanceTracker()
    handler = make_handler(
        tracker,
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="http://localhost:5173"),
        logging.getLogger("test_validation"),
    )

    status, _, err = invoke_http(
        handler,
        "POST",
        "/expenses",
        {"description": "Coffee", "amount_cents": -500, "date": "2026-12-03"},
    )
    assert status == 400
    assert err is not None and "error" in err

    status, _, updated = invoke_http(
        handler,
        "PUT",
        "/budgets/dining",
        {"limit_cents": 25000},
    )
    assert status == 200
    assert updated == {"category": "dining", "limit_cents": 25000}

    status, _, missing = invoke_http(
        handler,
        "PUT",
        "/budgets/unknown",
        {"limit_cents": 1000},
    )
    assert status == 404
    assert missing is not None and "error" in missing


def test_expense_publishes_categorization_and_budget_alert_events() -> None:
    event_hub = EventHub()
    handler = make_handler(
        FinanceTracker(),
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="", events_token="test-token"),
        logging.getLogger("test_realtime"),
        event_hub=event_hub,
    )

    status, _, _ = invoke_http(
        handler,
        "POST",
        "/expenses",
        {"description": "Trader Joe's groceries", "amount_cents": 42000, "date": "2026-12-03"},
    )

    assert status == 201
    batch = event_hub.events_after(0)
    assert [event.name for event in batch.events] == ["expense.categorized", "budget.alert"]
    assert batch.events[0].payload["category"] == "groceries"
    assert batch.events[1].payload["budget_status"]["alert_level"] == "warning"


def test_event_replay_ignores_duplicates_and_reports_expired_cursors() -> None:
    event_hub = EventHub(history_limit=2)
    event_hub.publish("expense.categorized", {"expense_id": "one"})
    event_hub.publish("budget.alert", {"expense_id": "one"})

    first_replay = event_hub.events_after(1)
    assert [event.event_id for event in first_replay.events] == [2]
    assert event_hub.events_after(2).events == ()

    event_hub.publish("expense.categorized", {"expense_id": "two"})
    stale_replay = event_hub.events_after(0)
    assert stale_replay.stale_cursor
    assert stale_replay.latest_id == 3


def test_realtime_endpoint_requires_configured_bearer_token() -> None:
    handler = make_handler(
        FinanceTracker(),
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="", events_token="secret"),
        logging.getLogger("test_realtime_auth"),
    )

    status, _, body = invoke_http(handler, "GET", "/events?month=2026-12")
    assert status == 401
    assert body == {"error": "A valid bearer token is required."}

    status, _, body = invoke_http(
        handler,
        "GET",
        "/events?month=2026-12",
        extra_headers={"Authorization": "Bearer secret", "Last-Event-ID": "not-an-id"},
    )
    assert status == 400
    assert body == {"error": "Last-Event-ID must be a non-negative integer."}

    unconfigured_handler = make_handler(
        FinanceTracker(),
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin=""),
        logging.getLogger("test_realtime_auth_unconfigured"),
    )
    status, _, body = invoke_http(unconfigured_handler, "GET", "/events?month=2026-12")
    assert status == 503
    assert body == {"error": "Realtime events are not configured."}


def test_sse_stream_sends_initial_and_expired_cursor_snapshots() -> None:
    class DisconnectingEventHub(EventHub):
        def wait_for_events_after(self, cursor: int, timeout: float):
            raise ConnectionAbortedError

    event_hub = DisconnectingEventHub(history_limit=1)
    event_hub.publish("expense.categorized", {"expense_id": "first"})
    event_hub.publish("budget.alert", {"expense_id": "second"})
    handler = make_handler(
        FinanceTracker(),
        ServerConfig(host="127.0.0.1", port=8090, allowed_origin="", events_token="secret"),
        logging.getLogger("test_realtime_stream"),
        event_hub=event_hub,
    )

    def request_stream(headers: dict[str, str]) -> str:
        lines = ["GET /events?month=2026-12 HTTP/1.1", "Host: 127.0.0.1:8090"]
        lines.extend(f"{key}: {value}" for key, value in headers.items())
        sock = _FakeSocket(("\r\n".join(lines) + "\r\n\r\n").encode("utf-8"))
        handler(sock, ("127.0.0.1", 52000), None)
        return sock.raw_response.decode("utf-8")

    initial = request_stream({"Authorization": "Bearer secret"})
    assert "Content-Type: text/event-stream; charset=utf-8" in initial
    assert 'event: budget.snapshot\ndata: {"month":"2026-12"' in initial
    assert '"reason":"initial"' in initial

    recovered = request_stream(
        {"Authorization": "Bearer secret", "Last-Event-ID": "0"}
    )
    assert "id: 2\nevent: budget.snapshot" in recovered
    assert '"reason":"cursor_expired"' in recovered
