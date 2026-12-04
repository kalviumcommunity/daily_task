import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from app.travel import ForbiddenError, NotFoundError, TravelError


def make_handler(store):
    class TravelHandler(BaseHTTPRequestHandler):
        def send_json(self, status, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def send_error(self, exc):
            self.send_json(exc.status_code, {"error": exc.__class__.__name__, "message": str(exc)})

        def do_POST(self):
            path = urlparse(self.path).path
            marker = "/api/trips/"
            if not path.startswith(marker) or not path.endswith("/activities"):
                self.send_json(404, {"error": "NotFoundError", "message": "Endpoint was not found."})
                return

            trip_id = path[len(marker):-len("/activities")]
            try:
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length))
                if not isinstance(payload, dict):
                    raise TravelError("Request body must be a JSON object.")
                activity = store.add_activity(
                    trip_id,
                    payload.get("actor"),
                    payload.get("title"),
                    payload.get("start"),
                    payload.get("end"),
                )
                self.send_json(201, activity)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                self.send_error(TravelError("Request body must be valid JSON.") )
            except TravelError as exc:
                self.send_error(exc)

        def do_GET(self):
            path = urlparse(self.path).path
            marker = "/api/trips/"
            if path.startswith(marker) and path.endswith("/activities"):
                trip_id = path[len(marker):-len("/activities")]
                try:
                    self.send_json(200, {"data": store.list_activities(trip_id)})
                except TravelError as exc:
                    self.send_error(exc)
                return
            self.send_json(404, {"error": "NotFoundError", "message": "Endpoint was not found."})

        def log_message(self, format, *args):
            return

    return TravelHandler
