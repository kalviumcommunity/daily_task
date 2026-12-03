import json
import os
import re
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, urlsplit
from uuid import uuid4


PROJECTS = {}
FEEDBACK = {}
DATA_LOCK = threading.Lock()
MAX_BODY_SIZE = 16_384
PROJECT_PATH = re.compile(r"^/api/projects/([0-9a-f-]+)/feedback$")


def now():
    return datetime.now(timezone.utc).isoformat()


class PortfolioHandler(BaseHTTPRequestHandler):
    def send_json(self, status, payload, headers=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status, code, message):
        self.send_json(status, {"error": {"code": code, "message": message}})

    def read_json(self):
        if self.headers.get_content_type() != "application/json":
            self.send_error_json(
                415, "unsupported_media_type", "Content-Type must be application/json."
            )
            return None

        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_error_json(400, "invalid_content_length", "Content-Length is invalid.")
            return None

        if length <= 0:
            self.send_error_json(400, "invalid_json", "Request body must be a JSON object.")
            return None
        if length > MAX_BODY_SIZE:
            self.send_error_json(413, "payload_too_large", "Request body exceeds 16384 bytes.")
            return None

        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_error_json(400, "invalid_json", "Request body must be valid JSON.")
            return None
        if not isinstance(payload, dict):
            self.send_error_json(400, "invalid_json", "Request body must be a JSON object.")
            return None
        return payload

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/projects":
            with DATA_LOCK:
                projects = list(PROJECTS.values())
            self.send_json(200, {"data": projects, "count": len(projects)})
            return

        match = PROJECT_PATH.fullmatch(path)
        if match:
            project_id = match.group(1)
            with DATA_LOCK:
                if project_id not in PROJECTS:
                    self.send_error_json(404, "project_not_found", "Project was not found.")
                    return
                feedback = list(FEEDBACK.get(project_id, []))
            self.send_json(200, {"data": feedback, "count": len(feedback)})
            return

        self.send_error_json(404, "not_found", "Endpoint was not found.")

    def do_POST(self):
        path = urlparse(self.path).path
        payload = self.read_json()
        if payload is None:
            return

        if path == "/api/projects":
            self.create_project(payload)
            return

        match = PROJECT_PATH.fullmatch(path)
        if match:
            self.create_feedback(match.group(1), payload)
            return

        self.send_error_json(404, "not_found", "Endpoint was not found.")

    def create_project(self, payload):
        allowed = {"title", "description", "owner", "repo_url"}
        if set(payload) - allowed:
            self.send_error_json(400, "validation_error", "Request contains unknown fields.")
            return
        for field, maximum in (
            ("title", 100),
            ("description", 2000),
            ("owner", 100),
        ):
            value = payload.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > maximum:
                self.send_error_json(
                    400,
                    "validation_error",
                    f"{field} must be a non-empty string of at most {maximum} characters.",
                )
                return

        repo_url = payload.get("repo_url")
        if repo_url is not None:
            if not isinstance(repo_url, str) or len(repo_url) > 2048:
                self.send_error_json(
                    400, "validation_error", "repo_url must be an HTTP or HTTPS URL."
                )
                return
            try:
                parsed_url = urlsplit(repo_url)
            except ValueError:
                parsed_url = None
            if (
                parsed_url is None
                or parsed_url.scheme not in ("http", "https")
                or not parsed_url.netloc
            ):
                self.send_error_json(
                    400, "validation_error", "repo_url must be an HTTP or HTTPS URL."
                )
                return

        project = {
            "id": str(uuid4()),
            "title": payload["title"].strip(),
            "description": payload["description"].strip(),
            "owner": payload["owner"].strip(),
            "repo_url": repo_url,
            "created_at": now(),
        }
        with DATA_LOCK:
            PROJECTS[project["id"]] = project
            FEEDBACK[project["id"]] = []
        self.send_json(201, project)

    def create_feedback(self, project_id, payload):
        allowed = {"author_name", "rating", "comment"}
        if set(payload) - allowed:
            self.send_error_json(400, "validation_error", "Request contains unknown fields.")
            return

        author = payload.get("author_name")
        comment = payload.get("comment")
        rating = payload.get("rating")
        if not isinstance(author, str) or not author.strip() or len(author) > 100:
            self.send_error_json(
                400,
                "validation_error",
                "author_name must be a non-empty string of at most 100 characters.",
            )
            return
        if type(rating) is not int or not 1 <= rating <= 5:
            self.send_error_json(400, "validation_error", "rating must be an integer from 1 to 5.")
            return
        if not isinstance(comment, str) or not comment.strip() or len(comment) > 1000:
            self.send_error_json(
                400,
                "validation_error",
                "comment must be a non-empty string of at most 1000 characters.",
            )
            return

        item = {
            "id": str(uuid4()),
            "project_id": project_id,
            "author_name": author.strip(),
            "rating": rating,
            "comment": comment.strip(),
            "created_at": now(),
        }
        with DATA_LOCK:
            if project_id not in PROJECTS:
                self.send_error_json(404, "project_not_found", "Project was not found.")
                return
            FEEDBACK[project_id].append(item)
        self.send_json(201, item)

    def log_message(self, format, *args):
        print("%s - %s" % (self.address_string(), format % args), flush=True)


if __name__ == "__main__":
    host = os.environ.get("PORTFOLIO_HOST", "127.0.0.1")
    port = int(os.environ.get("PORTFOLIO_PORT", "8081"))
    server = ThreadingHTTPServer((host, port), PortfolioHandler)
    print(f"Portfolio API listening on http://{host}:{port}", flush=True)
    server.serve_forever()
