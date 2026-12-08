# Day 13 — Realtime Budget Alerts

The Day-9 personal finance tracker now publishes expense categorization and
monthly budget threshold changes over Server-Sent Events (SSE). The stream is
`GET /events?month=YYYY-MM` in
[`day-9-finance-http-debugging/app/server.py`](../day-9-finance-http-debugging/app/server.py);
the bounded event history is in
[`app/realtime.py`](../day-9-finance-http-debugging/app/realtime.py).

## Run and verify

From the repository root in PowerShell:

```powershell
$env:FINANCE_EVENTS_TOKEN = [guid]::NewGuid().ToString("N")
Set-Location day-9-finance-http-debugging
python -m app.server
```

Connect using an SSE client that supports request headers, for example:

```powershell
curl.exe -N -H "Authorization: Bearer $env:FINANCE_EVENTS_TOKEN" `
  "http://127.0.0.1:8090/events?month=2026-12"
```

Run the focused tests from the finance project directory:

```powershell
python -m pytest tests -v
```

## Event contract

Every event has a strictly increasing numeric SSE `id`, an `event` name, and a
JSON `data` payload:

- `expense.categorized`: emitted after a successful expense insert; includes
  `expense_id`, `month`, `category`, description, amount in cents, and the
  resulting `budget_status`.
- `budget.alert`: emitted when that expense leaves its category at the 80%
  warning threshold or above; includes `expense_id`, `month`, `category`, and
  the resulting `budget_status` (`warning` or `exceeded`).
- `budget.snapshot`: initial connection or recovery event containing `month`,
  all current budget statuses, and `reason` (`initial` or `cursor_expired`).

Example:

```text
id: 17
event: budget.alert
data: {"expense_id":"a1b2c3d4e5","month":"2026-12","category":"groceries","budget_status":{"category":"groceries","month":"2026-12","limit_cents":50000,"spent_cents":42000,"remaining_cents":8000,"utilization_pct":84.0,"alert_level":"warning","alert_message":"groceries budget reached 84.0% ($420.00 / $500.00)."}}
```

## Reconnect, authorization, and event freshness

- Set `FINANCE_EVENTS_TOKEN` to enable the stream. Requests must include
  `Authorization: Bearer <token>`; missing/incorrect credentials return `401`,
  and an unset server token returns `503`. Tokens are compared in constant
  time. CORS is only a browser-origin policy, not authorization.
- On first connection the server sends a current `budget.snapshot`. On
  reconnect, an SSE client sends its saved cursor as `Last-Event-ID`; retained
  events with higher IDs are replayed before live events resume.
- The server keeps the latest 256 events in process memory. If the cursor has
  fallen behind that window (or is ahead of the current sequence), the server
  sends a fresh `budget.snapshot` instead of replaying incomplete history.
- Consumers should apply events only when `id` is greater than their last
  applied ID. This makes replay effectively at-least-once while ignoring
  duplicates; snapshots replace the consumer's current month state.

The stream token is global to this single-user, in-memory demo and protects
only `/events`; the existing finance HTTP endpoints retain their Day-9
behavior. Use HTTPS for non-loopback deployments. A multi-user deployment
needs user-scoped authorization and a shared durable event log.

## Trade-off and observed test output

SSE reuses HTTP and provides browser/client-managed reconnects, while avoiding
a WebSocket dependency and bidirectional protocol complexity. The trade-off is
that this implementation is one-way and its bounded history is process-local:
restarts or multiple server workers require a fresh snapshot, not durable
cross-worker replay.

```text
tests/test_finance.py::test_expense_categorization_and_monthly_budget_alerts PASSED
tests/test_finance.py::test_cors_preflight_failure_and_fix PASSED
tests/test_finance.py::test_validation_errors_and_budget_update PASSED
tests/test_finance.py::test_expense_publishes_categorization_and_budget_alert_events PASSED
tests/test_finance.py::test_event_replay_ignores_duplicates_and_reports_expired_cursors PASSED
tests/test_finance.py::test_realtime_endpoint_requires_configured_bearer_token PASSED
tests/test_finance.py::test_sse_stream_sends_initial_and_expired_cursor_snapshots PASSED
============================== 7 passed in 0.13s ==============================
```
