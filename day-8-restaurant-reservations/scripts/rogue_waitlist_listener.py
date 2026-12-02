"""Simulated rogue/stale service holding the restaurant reservation port."""

import os
import signal
import socket
import sys
import time


def main() -> int:
    host = os.environ.get("RESERVATION_HOST", "127.0.0.1")
    port = int(os.environ.get("RESERVATION_PORT", "8085"))
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind((host, port))
    sock.listen(5)
    print(f"rogue-waitlist-worker pid={os.getpid()} listening on {host}:{port}", flush=True)

    stop = False

    def handle_signal(_signum, _frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        sock.settimeout(0.5)
        while not stop:
            try:
                conn, _ = sock.accept()
                conn.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 21\r\n\r\nlegacy waitlist busy\n")
                conn.close()
            except TimeoutError:
                continue
    finally:
        sock.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
