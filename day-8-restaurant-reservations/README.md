# Day 8 — Linux Troubleshooting & Restaurant Reservation Service

A self-contained HTTP service for managing restaurant table reservations (enforcing **party size**, **availability**, and **cancellation rules**), paired with a reproducible **port-bind failure simulation** and **Linux/Bash troubleshooting runbook**.

## Setup & Quick Start

Requires Python 3.11+ (uses only the Python standard library).

```bash
cd day-8-restaurant-reservations
python -m app.server
```

Default configuration (overridable via environment variables):

| Variable | Default | Purpose |
| --- | --- | --- |
| `RESERVATION_HOST` | `127.0.0.1` | Bind interface |
| `RESERVATION_PORT` | `8085` | Listening TCP port |
| `RESERVATION_DATA_FILE` | `data/reservations.json` | JSON reservation store |
| `RESERVATION_LOG_FILE` | `logs/reservation.log` | Structured service log |
| `MAX_PARTY_SIZE` | `8` | Maximum guests per online booking |
| `CANCELLATION_CUTOFF_HOURS` | `2.0` | Free-cancellation window before slot |
| `LATE_CANCEL_FEE_PER_GUEST` | `15.0` | Per-guest fee for late cancellations |
| `RESERVATION_ADMIN_TOKEN` | unset | Bearer token required to list or cancel reservations |

### API Endpoints

- `GET /health` — Service status, PID, bound address, file paths, and active rules.
- `GET /availability?date=YYYY-MM-DD&slot=19:00&party_size=4` — Lists open tables fitting the party for slots `17:30`, `19:00`, `20:30`, `22:00`.
- `GET /reservations` — Lists reservations (optional `date` and `status` filters); requires `Authorization: Bearer <RESERVATION_ADMIN_TOKEN>`.
- `POST /reservations` — Books the smallest available table that fits `party_size`.
- `POST /reservations/<id>/cancel` — Cancels a booking, applying the free/late cancellation rule and releasing the table; requires the admin bearer token.

Set `RESERVATION_ADMIN_TOKEN` before starting the service to enable reservation listing and cancellation. If it is unset, these management endpoints fail closed with `503`; if a request omits or supplies an invalid token, they return `401`. Keep the token out of source control and use a secret manager and HTTPS-terminating reverse proxy for remote deployments. Public booking and availability remain unchanged.

### Run Unit Tests

```bash
python -m unittest discover -s day-8-restaurant-reservations/tests -t day-8-restaurant-reservations -v
```

### Run Port-Conflict Simulation (Bash / WSL / Linux)

```bash
bash scripts/simulate_port_conflict.sh
bash scripts/troubleshoot.sh
```

## Design Decisions

1. **Best-fit table allocation**: Tables (`T1:2`, `T2:2`, `T3:4`, `T4:4`, `T5:6`, `T6:8`) are sorted by `(capacity, table_id)` when booking so a party of 2 uses a 2-top instead of consuming the 8-top.
2. **Party-size guardrails**: Rejects booleans, non-integers, sizes `< 1`, and parties `> MAX_PARTY_SIZE` (`400 Bad Request`) so large private-dining requests route to the host desk.
3. **Time-gated cancellation policy**: Cancellations `>= 2.0` hours before the slot receive `cancelled_free` (`$0.00` fee); cancellations inside `2.0` hours receive `cancelled_late` (`$15.00 * party_size`); past-slot or duplicate cancellations return `409 Conflict`. Both free and late cancellations immediately release the table.
4. **Explicit bind-failure diagnostics**: `allow_reuse_address` defaults to `False` in `build_server()` so port conflicts fail loudly instead of silently hijacking sockets, and `OSError` handlers log structured `BIND_FAILED EADDRINUSE` / `EACCES` messages with remediation hints to `logs/reservation.log`.
5. **Permission-aware persistence**: Storage and log setup explicitly catches `PermissionError` (`StoragePermissionError` / stderr fallback) rather than crashing opaquely.

## 5 Linux Troubleshooting Commands Used

> **Environment note**: On this Windows host, `wsl --list --verbose` only had `docker-desktop` (`Stopped`) with no Ubuntu/Debian WSL distro installed, so the live scripts were executed in Git Bash (`MINGW64_NT-10.0-26300`). Each command below lists both the Linux/WSL command and the fallback run in Git Bash.

1. **Inspect processes (`ps`)** — Find running Python/reservation/stale waitlist processes and their PIDs:
   ```bash
   ps -ef | grep -E "python|rogue_waitlist"
   ```
   Observed output during the port conflict:
   `ishu6    1524    1520 ?        10:22:17 C:\...\python.exe scripts/rogue_waitlist_listener.py`

2. **Inspect disk space (`df`)** — Confirm disk exhaustion is not blocking `logs/reservation.log` or `data/reservations.json` writes:
   ```bash
   df -h .
   ```
   Observed output: `C: 147G size, 133G used, 14G avail (91% used)`.

3. **Inspect listening ports (`ss` / `lsof`, or `netstat` in Git Bash)** — Identify which PID holds port `8085`:
   ```bash
   ss -tulpn | grep :8085          # Linux / WSL
   lsof -i :8085                    # Linux / macOS
   netstat -ano | grep 8085         # Git Bash / Windows fallback
   ```
   Observed output: `TCP    127.0.0.1:8085         0.0.0.0:0              LISTENING       7516`.

4. **Inspect file & directory permissions (`ls -la`)** — Verify the service user can read/write `data/` and `logs/`:
   ```bash
   ls -la logs data
   ```
   Observed output: `drwxr-xr-x` on `logs/` and `data/`, `-rw-r--r--` on `reservations.json` and `reservation.log`.

5. **Inspect service logs (`tail` + `grep`)** — Check startup errors and reservation events:
   ```bash
   grep -iE "BIND_FAILED|ERROR|WARNING|reservation_" logs/reservation.log | tail -n 15
   ```
   Observed output: `2026-12-02T10:22:19 [ERROR] pid=3016 BIND_FAILED EADDRINUSE: Port 8085 on 127.0.0.1 is already in use ...`

## Troubleshooting Walkthrough: Service Cannot Bind to Port `8085`

1. **Symptom**: Starting `python -m app.server` exits immediately with status `1`.
2. **Log check (`tail -n 10 logs/reservation.log`)**: Shows `BIND_FAILED EADDRINUSE: Port 8085 on 127.0.0.1 is already in use`.
3. **Rule out disk/permission causes**: `df -h .` confirms `14G` free; `ls -la logs data` confirms `-rw-r--r--` ownership by the service user.
4. **Identify culprit**: `netstat -ano | grep 8085` (or `ss -tulpn` / `lsof -i :8085` on Linux/WSL) reveals a listener on `127.0.0.1:8085`, and `ps -ef | grep -E "python|rogue_waitlist"` identifies `scripts/rogue_waitlist_listener.py` (a simulated stale waitlist daemon left running on the reservation port).
5. **Remediate & verify**: Terminate the stale worker (`kill <PID>`), restart `python -m app.server`, and verify `GET http://127.0.0.1:8085/health` returns `200 OK` with `"status": "ok"`.
