#!/usr/bin/env bash
# Five core Linux troubleshooting inspections for the restaurant reservation service.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${RESERVATION_PORT:-8085}"

echo "[1/5] Processes (ps):"
ps -ef | grep -E "PID|python|reservation|waitlist" | grep -v grep || true

echo ""
echo "[2/5] Disk usage (df):"
df -h "$ROOT_DIR"

echo ""
echo "[3/5] Port bindings (ss / lsof / netstat):"
if command -v ss >/dev/null 2>&1; then
  ss -tulpn | grep -E "Netid|:${PORT}" || true
elif command -v lsof >/dev/null 2>&1; then
  lsof -i ":${PORT}" || true
else
  netstat -ano | grep -E "Proto|${PORT}" || true
fi

echo ""
echo "[4/5] File & directory permissions (ls -la):"
ls -la "$ROOT_DIR/logs" "$ROOT_DIR/data" 2>/dev/null || ls -la "$ROOT_DIR"

echo ""
echo "[5/5] Service error logs (tail + grep):"
if [[ -f "$ROOT_DIR/logs/reservation.log" ]]; then
  grep -iE "BIND_FAILED|ERROR|WARNING|reservation_" "$ROOT_DIR/logs/reservation.log" | tail -n 15 || true
else
  echo "No log file at $ROOT_DIR/logs/reservation.log yet."
fi
