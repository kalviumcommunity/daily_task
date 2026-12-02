#!/usr/bin/env bash
# Reproduce and troubleshoot a simulated port-bind failure for the restaurant reservation service.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PORT="${RESERVATION_PORT:-8085}"
HOST="${RESERVATION_HOST:-127.0.0.1}"
LOG_FILE="$ROOT_DIR/logs/reservation.log"
mkdir -p "$ROOT_DIR/logs" "$ROOT_DIR/data"

echo "=== 1. Starting simulated stale waitlist worker on ${HOST}:${PORT} ==="
python scripts/rogue_waitlist_listener.py &
ROGUE_PID=$!
sleep 1

cleanup() {
  if kill -0 "$ROGUE_PID" 2>/dev/null; then
    kill "$ROGUE_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

echo "=== 2. Attempting to start reservation service on ${HOST}:${PORT} (expected to fail) ==="
set +e
RESERVATION_HOST="$HOST" RESERVATION_PORT="$PORT" python -m app.server
APP_EXIT=$?
set -e
echo "Reservation service exited with status: $APP_EXIT"

echo "=== 3. Inspecting logs, ports, processes, disk, and permissions ==="
echo "--- Logs (tail) ---"
tail -n 10 "$LOG_FILE"

echo "--- Processes ---"
ps -ef | grep -E "python|rogue_waitlist" || true

echo "--- Disk ---"
df -h "$ROOT_DIR"

echo "--- Permissions ---"
ls -la "$ROOT_DIR/logs" "$ROOT_DIR/data"

echo "--- Listening Ports ---"
if command -v ss >/dev/null 2>&1; then
  ss -tulpn | grep ":${PORT}" || true
elif command -v lsof >/dev/null 2>&1; then
  lsof -i ":${PORT}" || true
else
  netstat -ano | grep "${PORT}" || true
fi

echo "=== 4. Remediating conflict: stopping rogue PID ${ROGUE_PID} ==="
kill "$ROGUE_PID"
wait "$ROGUE_PID" 2>/dev/null || true
sleep 1

echo "=== 5. Restarting reservation service and verifying /health ==="
RESERVATION_HOST="$HOST" RESERVATION_PORT="$PORT" python -m app.server &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT
sleep 1

python -c "import urllib.request; print(urllib.request.urlopen('http://${HOST}:${PORT}/health').read().decode())"
kill "$SERVER_PID" 2>/dev/null || true
wait "$SERVER_PID" 2>/dev/null || true
echo "=== Port conflict troubleshooting simulation completed cleanly ==="
