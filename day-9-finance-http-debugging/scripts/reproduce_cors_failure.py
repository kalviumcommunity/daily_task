"""Live loopback reproduction of DNS, TCP, and CORS preflight debugging."""

from http.client import HTTPConnection
import json
import socket
import threading

from app.finance import FinanceTracker
from app.server import ServerConfig, build_server


def run_step(host: str, port: int, allowed_origin: str, frontend_origin: str) -> None:
    tracker = FinanceTracker()
    config = ServerConfig(host=host, port=port, allowed_origin=allowed_origin)
    server = build_server(config, tracker=tracker)
    actual_port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        # 1. DNS check for localhost
        addrs = socket.getaddrinfo("localhost", actual_port, type=socket.SOCK_STREAM)
        resolved = [f"{family.name} {sockaddr[0]}:{sockaddr[1]}" for family, _, _, _, sockaddr in addrs]
        print(f"[DNS] localhost -> {resolved}")

        # 2. TCP connect check
        with socket.create_connection((host, actual_port), timeout=2) as tcp_sock:
            print(f"[TCP] connected to {tcp_sock.getpeername()}")

        # 3. CORS preflight OPTIONS check (simulating browser fetch with JSON body)
        conn = HTTPConnection(host, actual_port, timeout=3)
        conn.request(
            "OPTIONS",
            "/expenses",
            headers={
                "Origin": frontend_origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Content-Type",
            },
        )
        preflight = conn.getresponse()
        preflight_body = preflight.read().decode("utf-8")
        print(
            f"[CORS OPTIONS allowed={allowed_origin}] status={preflight.status} "
            f"ACAO={preflight.getheader('Access-Control-Allow-Origin')!r} body={preflight_body}"
        )

        # 4. Only issue browser POST if preflight passed (status 204 and ACAO matches)
        if preflight.status == 204 and preflight.getheader("Access-Control-Allow-Origin") == frontend_origin:
            payload = json.dumps(
                {
                    "description": "Trader Joe's groceries",
                    "amount_cents": 52500,
                    "date": "2026-12-03",
                }
            )
            conn.request(
                "POST",
                "/expenses",
                body=payload,
                headers={
                    "Content-Type": "application/json",
                    "Origin": frontend_origin,
                },
            )
            post_resp = conn.getresponse()
            post_data = json.loads(post_resp.read().decode("utf-8"))
            print(
                f"[HTTP POST /expenses] status={post_resp.status} "
                f"category={post_data['expense']['category']} "
                f"alert={post_data['budget_status']['alert_level']} "
                f"msg={post_data['budget_status']['alert_message']}"
            )
        else:
            print("[BROWSER BLOCKED] Browser aborted POST /expenses because CORS preflight failed.")
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    print("=== Case 1: Reproduce CORS preflight failure (wrong allowed origin) ===")
    run_step("127.0.0.1", 0, allowed_origin="http://localhost:3000", frontend_origin="http://localhost:5173")
    print("\n=== Case 2: After fix (CORS_ALLOWED_ORIGIN=http://localhost:5173) ===")
    run_step("127.0.0.1", 0, allowed_origin="http://localhost:5173", frontend_origin="http://localhost:5173")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
