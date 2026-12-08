# Day 9 — Networking & HTTP Debugging: Personal Finance Tracker

A personal finance tracker API and browser dashboard with **rule-based expense categorization** and **monthly budget alerts** (`warning` at 80%, `exceeded` above 100%), built to trace and debug the full browser-to-server HTTP/CORS request path.

## Quick Start

Requires Python 3.11+ (`pytest` for the test suite).

```bash
cd day-9-finance-http-debugging
python -m app.server
```

Open `http://127.0.0.1:8090/` in a browser, or run the test suite and live failure reproduction:

```bash
python -m pytest day-9-finance-http-debugging/tests -v
PYTHONPATH=day-9-finance-http-debugging python day-9-finance-http-debugging/scripts/reproduce_cors_failure.py
```

To enable the realtime event stream, set `FINANCE_EVENTS_TOKEN` before starting
the server. The token is required only by `GET /events`; the existing finance
endpoints retain their original Day-9 behavior. See
[`day-13-realtime-events/`](../day-13-realtime-events/) for the event contract
and reconnect behavior.

### API Endpoints

- `GET /` — Minimal browser dashboard for submitting expenses and viewing monthly budget alerts.
- `GET /health` — Returns service bind address and configured `CORS_ALLOWED_ORIGIN`.
- `POST /expenses` — Categorizes an expense (`groceries`, `dining`, `utilities`, `transport`, `housing`, `entertainment`, `other`) and returns the updated monthly budget status (`201 Created` or `400 Bad Request`).
- `GET /expenses?month=YYYY-MM&category=...` — Lists filtered expenses (`200 OK`).
- `GET /budgets?month=YYYY-MM` — Lists monthly spend, remaining budget, utilization `%`, and active alerts (`200 OK`).
- `GET /events?month=YYYY-MM` — Authenticated Server-Sent Events stream for categorized expenses and budget alerts; requires `Authorization: Bearer <FINANCE_EVENTS_TOKEN>`.
- `PUT /budgets/<category>` — Updates a category's monthly limit (`200 OK`, `400`/`404` on invalid input).

## Request Path Investigation (Browser to Server)

Tracing a browser request from the finance dashboard (`http://localhost:5173`) calling `POST http://127.0.0.1:8090/expenses` with `Content-Type: application/json`:

1. **DNS Resolution**:
   - The browser resolves the target hostname via the OS resolver / `hosts` file / DNS (`A` and `AAAA` records).
   - Observed locally: `localhost` resolved to both `AF_INET6 ::1` and `AF_INET 127.0.0.1`. If a browser tries `::1` first while the Python server binds only IPv4 `127.0.0.1`, the initial IPv6 `SYN` receives `RST` (`ECONNREFUSED`) before falling back to IPv4 (or failing outright in strict clients).
2. **TCP & TLS**:
   - **TCP**: Client and server complete the 3-way handshake (`SYN -> SYN-ACK -> ACK`) to open a socket on port `8090`.
   - **TLS**: Over HTTPS in production, a TLS 1.3 handshake (`ClientHello` with SNI -> `ServerHello` + certificate chain verification -> session keys) encrypts HTTP traffic and prevents MITM tampering of financial figures; locally on loopback we use plain HTTP (`127.0.0.1:8090`).
3. **HTTP Status Codes**:
   - `200 OK`: `GET /budgets`, `GET /expenses`, `GET /health`, `PUT /budgets/<category>`.
   - `201 Created`: `POST /expenses` succeeded and recorded the expense.
   - `204 No Content`: `OPTIONS /expenses` CORS preflight approved.
   - `400 Bad Request`: Negative/non-integer `amount_cents`, invalid `YYYY-MM-DD`, or unsupported category.
   - `403 Forbidden`: `OPTIONS` preflight rejected because `Origin` does not match `CORS_ALLOWED_ORIGIN`.
   - `404 Not Found`: Unknown endpoint or unknown budget category.
4. **CORS (Cross-Origin Resource Sharing)**:
   - Because `POST /expenses` carries `Content-Type: application/json` from `http://localhost:5173` to `:8090` (different port = different origin), the browser sends a preflight `OPTIONS /expenses` with `Origin`, `Access-Control-Request-Method: POST`, and `Access-Control-Request-Headers: Content-Type`.
   - Note why `curl` can mislead debugging: `curl` does not enforce browser Same-Origin Policy or send preflight `OPTIONS` automatically, so `curl POST /expenses` succeeds even when browsers block the request.

## Reproduced Failure & Diagnosis

Running `scripts/reproduce_cors_failure.py` reproduces a cross-origin API failure caused by a stale `CORS_ALLOWED_ORIGIN=http://localhost:3000` while the frontend runs on `http://localhost:5173`:

- **Symptom**: Browser `fetch('/expenses', { method: 'POST', ... })` fails in the UI with a network/CORS error; no expense is recorded.
- **Diagnosis**:
  - DNS and TCP succeeded (`127.0.0.1` connected), proving the failure was not a dead port or firewall drop.
  - Inspecting the HTTP layer showed `OPTIONS /expenses` returned **`403 Forbidden`** with **`Access-Control-Allow-Origin: None`** (`cors_preflight_blocked origin=http://localhost:5173 allowed=http://localhost:3000`), causing the browser to abort `POST /expenses` before sending the JSON body.
- **Fix & Verification**: Setting `CORS_ALLOWED_ORIGIN=http://localhost:5173` makes `OPTIONS /expenses` return `204 No Content` with `Access-Control-Allow-Origin: http://localhost:5173`, allowing `POST /expenses` (`201 Created`) to categorize `"Trader Joe's groceries"` under `groceries` and fire the `exceeded` budget alert.

### Observed Test Output

```text
$ python -m pytest day-9-finance-http-debugging/tests -v
day-9-finance-http-debugging/tests/test_finance.py::test_expense_categorization_and_monthly_budget_alerts PASSED [ 33%]
day-9-finance-http-debugging/tests/test_finance.py::test_cors_preflight_failure_and_fix PASSED [ 66%]
day-9-finance-http-debugging/tests/test_finance.py::test_validation_errors_and_budget_update PASSED [100%]
============================== 3 passed in 0.53s ==============================
```

```text
$ PYTHONPATH=day-9-finance-http-debugging python day-9-finance-http-debugging/scripts/reproduce_cors_failure.py
=== Case 1: Reproduce CORS preflight failure (wrong allowed origin) ===
[DNS] localhost -> ['AF_INET6 ::1:63339', 'AF_INET 127.0.0.1:63339']
[TCP] connected to ('127.0.0.1', 63339)
[CORS OPTIONS allowed=http://localhost:3000] status=403 ACAO=None body={"error": "CORS preflight rejected: origin not allowed.", "origin": "http://localhost:5173", "allowed_origin": "http://localhost:3000"}
[BROWSER BLOCKED] Browser aborted POST /expenses because CORS preflight failed.

=== Case 2: After fix (CORS_ALLOWED_ORIGIN=http://localhost:5173) ===
[DNS] localhost -> ['AF_INET6 ::1:60057', 'AF_INET 127.0.0.1:60057']
[TCP] connected to ('127.0.0.1', 60057)
[CORS OPTIONS allowed=http://localhost:5173] status=204 ACAO='http://localhost:5173' body=
[HTTP POST /expenses] status=201 category=groceries alert=exceeded msg=groceries budget exceeded by $25.00 ($525.00 / $500.00).
```

## Trade-off Note

- **Strict origin allowlist vs wildcard `*` CORS**: Returning `403` and restricting `Access-Control-Allow-Origin` to an exact configured origin (`http://localhost:5173`) instead of `*` adds configuration friction whenever a frontend port or domain changes (as demonstrated in Case 1), but prevents arbitrary third-party websites opened in the user's browser from calling budget/expense endpoints or reading personal spending data.
- **Plain HTTP on loopback vs local TLS**: Local development binds plain HTTP on `127.0.0.1` to keep setup zero-dependency without self-signed certificate warnings, assuming TLS 1.3 termination happens at a reverse proxy (e.g., Nginx/Caddy/ALB) in production.
