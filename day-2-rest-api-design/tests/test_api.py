import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from app.server import DATA_LOCK, FEEDBACK, PROJECTS, PortfolioHandler


class PortfolioApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), PortfolioHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        with DATA_LOCK:
            PROJECTS.clear()
            FEEDBACK.clear()

    def request(self, method, path, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        body = json.dumps(payload) if payload is not None else None
        headers = {"Content-Type": "application/json"} if body else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = json.loads(response.read())
        status = response.status
        connection.close()
        return status, result

    def create_project(self):
        return self.request(
            "POST",
            "/api/projects",
            {
                "title": "Campus Garden",
                "description": "A student-led community garden.",
                "owner": "Vishwajeet",
                "repo_url": "https://example.com/campus-garden",
            },
        )

    def test_create_project_and_list_showcases(self):
        status, created = self.create_project()
        self.assertEqual(status, 201)
        self.assertEqual(created["title"], "Campus Garden")
        self.assertTrue(created["id"])

        status, listing = self.request("GET", "/api/projects")
        self.assertEqual(status, 200)
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["data"][0]["id"], created["id"])

    def test_submit_feedback_and_list_project_feedback(self):
        _, project = self.create_project()
        feedback = {
            "author_name": "Aarav",
            "rating": 5,
            "comment": "Clear goals and an impressive community impact.",
        }

        status, created = self.request(
            "POST", f"/api/projects/{project['id']}/feedback", feedback
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["rating"], 5)

        status, listing = self.request(
            "GET", f"/api/projects/{project['id']}/feedback"
        )
        self.assertEqual(status, 200)
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["data"][0]["comment"], feedback["comment"])

    def test_invalid_project_and_feedback_return_error_envelopes(self):
        status, error = self.request(
            "POST",
            "/api/projects",
            {"title": "", "description": "A project", "owner": "Vishwajeet"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "validation_error")

        status, error = self.request(
            "POST",
            "/api/projects/00000000-0000-0000-0000-000000000000/feedback",
            {"author_name": "Aarav", "rating": 6, "comment": "Too high"},
        )
        self.assertEqual(status, 400)
        self.assertEqual(error["error"]["code"], "validation_error")

    def test_feedback_for_unknown_project_returns_not_found(self):
        status, error = self.request(
            "GET", "/api/projects/00000000-0000-0000-0000-000000000000/feedback"
        )
        self.assertEqual(status, 404)
        self.assertEqual(error["error"]["code"], "project_not_found")

        status, error = self.request(
            "POST",
            "/api/projects/00000000-0000-0000-0000-000000000000/feedback",
            {
                "author_name": "Aarav",
                "rating": 5,
                "comment": "Clear goals and an impressive community impact.",
            },
        )
        self.assertEqual(status, 404)
        self.assertEqual(error["error"]["code"], "project_not_found")


if __name__ == "__main__":
    unittest.main()
