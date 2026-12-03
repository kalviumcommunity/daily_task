import json
import logging
import os
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from app.finance import FinanceError, FinanceTracker


@dataclass(frozen=True)
class ServerConfig:
    host: str
    port: int
    allowed_origin: str

    @classmethod
    def from_env(cls) -> "ServerConfig":
        return cls(
            host=os.environ.get("FINANCE_HOST", "127.0.0.1"),
            port=int(os.environ.get("FINANCE_PORT", "8090")),
            allowed_origin=os.environ.get("CORS_ALLOWED_ORIGIN", "http://localhost:5173"),
        )


def _dashboard_html(api_base: str) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Personal Finance Tracker</title>
  <style>
    body {{ font: 15px/1.5 system-ui, sans-serif; max-width: 780px; margin: 2rem auto; padding: 0 1rem; }}
    .card {{ border: 1px solid #ddd; border-radius: 8px; padding: 1rem; margin-bottom: 1rem; }}
    .alert-warning {{ color: #9a5b00; font-weight: 600; }}
    .alert-exceeded {{ color: #b00020; font-weight: 700; }}
    input, button {{ padding: 0.45rem 0.6rem; margin-right: 0.4rem; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 0.5rem; }}
    th, td {{ border-bottom: 1px solid #eee; text-align: left; padding: 0.45rem; }}
  </style>
</head>
<body>
  <h1>Personal Finance Tracker</h1>
  <p>API target: <code>{api_base}</code></p>
  <div class="card">
    <h2>Add Expense</h2>
    <input id="desc" placeholder="e.g. Trader Joe's groceries" value="Trader Joe's groceries">
    <input id="amount" type="number" step="0.01" value="425.00">
    <input id="date" value="2026-12-03">
    <button onclick="submitExpense()">Add</button>
    <pre id="status"></pre>
  </div>
  <div class="card">
    <h2>Monthly Budget Alerts (2026-12)</h2>
    <ul id="alerts"></ul>
    <table>
      <thead><tr><th>Category</th><th>Spent</th><th>Limit</th><th>Status</th></tr></thead>
      <tbody id="budgets"></tbody>
    </table>
  </div>
  <script>
    const API = {json.dumps(api_base)};
    async function refresh() {{
      const res = await fetch(`${{API}}/budgets?month=2026-12`);
      const data = await res.json();
      const alerts = document.getElementById("alerts");
      alerts.replaceChildren();
      for (const a of data.alerts) {{
        const li = document.createElement("li");
        li.className = `alert-${{a.alert_level}}`;
        li.textContent = `[${{a.alert_level.toUpperCase()}}] ${{a.alert_message}}`;
        alerts.append(li);
      }}
      const tbody = document.getElementById("budgets");
      tbody.replaceChildren();
      for (const b of data.budgets) {{
        const tr = document.createElement("tr");
        tr.innerHTML = `<td>${{b.category}}</td><td>$${{(b.spent_cents/100).toFixed(2)}}</td><td>$${{(b.limit_cents/100).toFixed(2)}}</td><td>${{b.alert_level || "ok"}}</td>`;
        tbody.append(tr);
      }}
    }}
    async function submitExpense() {{
      const desc = document.getElementById("desc").value;
      const amountCents = Math.round(parseFloat(document.getElementById("amount").value) * 100);
      const date = document.getElementById("date").value;
      try {{
        const res = await fetch(`${{API}}/expenses`, {{
          method: "POST",
          headers: {{"Content-Type": "application/json"}},
          body: JSON.stringify({{description: desc, amount_cents: amountCents, date}})
        }});
        const body = await res.json();
        document.getElementById("status").textContent = `${{res.status}} ${{JSON.stringify(body)}}`;
        await refresh();
      }} catch (err) {{
        document.getElementById("status").textContent = `Network/CORS failure: ${{err}}`;
      }}
    }}
    refresh();
  </script>
</body>
</html>"""


def make_handler(tracker: FinanceTracker, config: ServerConfig, logger: logging.Logger):
    class FinanceHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args) -> None:
            logger.info("http %s - %s", self.address_string(), format % args)

        def _cors_headers_for_origin(self) -> dict[str, str]:
            origin = self.headers.get("Origin")
            if not origin or not config.allowed_origin:
                return {}
            if config.allowed_origin == "*" or origin == config.allowed_origin:
                return {
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Methods": "GET, POST, PUT, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type",
                    "Vary": "Origin",
                }
            return {"Vary": "Origin"}

        def respond_json(self, status: int, payload: dict | list) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            for key, value in self._cors_headers_for_origin().items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(body)

        def respond_html(self, status: int, html: str) -> None:
            body = html.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def read_json(self) -> dict:
            raw_len = self.headers.get("Content-Length")
            if not raw_len:
                return {}
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise FinanceError("Invalid Content-Length header.") from exc
            try:
                data = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise FinanceError("Malformed JSON payload.") from exc
            if not isinstance(data, dict):
                raise FinanceError("JSON body must be an object.")
            return data

        def do_OPTIONS(self) -> None:
            origin = self.headers.get("Origin")
            cors_headers = self._cors_headers_for_origin()
            if origin and "Access-Control-Allow-Origin" not in cors_headers:
                logger.warning(
                    "cors_preflight_blocked origin=%s allowed=%s path=%s",
                    origin,
                    config.allowed_origin,
                    self.path,
                )
                self.respond_json(
                    403,
                    {
                        "error": "CORS preflight rejected: origin not allowed.",
                        "origin": origin,
                        "allowed_origin": config.allowed_origin,
                    },
                )
                return

            self.send_response(204)
            for key, value in cors_headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            try:
                if parsed.path == "/":
                    self.respond_html(200, _dashboard_html(f"http://{config.host}:{config.port}"))
                    return
                if parsed.path == "/health":
                    self.respond_json(
                        200,
                        {
                            "status": "ok",
                            "service": "personal-finance-tracker",
                            "bind": f"{config.host}:{config.port}",
                            "allowed_origin": config.allowed_origin,
                        },
                    )
                    return
                if parsed.path == "/expenses":
                    month = query.get("month", [None])[0]
                    category = query.get("category", [None])[0]
                    items = tracker.list_expenses(month=month, category=category)
                    self.respond_json(200, {"expenses": items, "count": len(items)})
                    return
                if parsed.path == "/budgets":
                    month = query.get("month", [""])[0]
                    self.respond_json(200, tracker.get_budgets(month))
                    return
                self.respond_json(404, {"error": "Endpoint not found."})
            except FinanceError as exc:
                self.respond_json(exc.status_code, {"error": str(exc)})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/expenses":
                    payload = self.read_json()
                    result = tracker.add_expense(
                        description=payload.get("description", ""),
                        amount_cents=payload.get("amount_cents"),
                        date_str=payload.get("date", ""),
                        category=payload.get("category"),
                    )
                    self.respond_json(201, result)
                    return
                self.respond_json(404, {"error": "Endpoint not found."})
            except FinanceError as exc:
                self.respond_json(exc.status_code, {"error": str(exc)})

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            parts = [p for p in parsed.path.split("/") if p]
            try:
                if len(parts) == 2 and parts[0] == "budgets":
                    payload = self.read_json()
                    updated = tracker.update_budget(parts[1], payload.get("limit_cents"))
                    self.respond_json(200, updated)
                    return
                self.respond_json(404, {"error": "Endpoint not found."})
            except FinanceError as exc:
                self.respond_json(exc.status_code, {"error": str(exc)})

    return FinanceHandler


def build_server(
    config: ServerConfig,
    tracker: FinanceTracker | None = None,
    logger: logging.Logger | None = None,
) -> ThreadingHTTPServer:
    active_logger = logger or logging.getLogger("finance_server")
    active_tracker = tracker or FinanceTracker()
    handler = make_handler(active_tracker, config, active_logger)
    return ThreadingHTTPServer((config.host, config.port), handler)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    config = ServerConfig.from_env()
    server = build_server(config)
    logging.info("Finance tracker listening on http://%s:%s", config.host, config.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
