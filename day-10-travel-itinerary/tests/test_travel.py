import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer

from app.server import make_handler
from app.travel import ForbiddenError, ItineraryStore, ValidationError


class TravelDomainTests(unittest.TestCase):
    def setUp(self):
        self.store = ItineraryStore()
        self.trip = self.store.create_trip("Goa workcation", "owner@example.com")

    def test_activity_end_must_be_after_start(self):
        with self.assertRaisesRegex(ValidationError, "end must be after start"):
            self.store.add_activity(
                self.trip["id"],
                "owner@example.com",
                "Museum",
                "2026-12-10T11:00:00",
                "2026-12-10T10:00:00",
            )

    def test_overlapping_activity_is_rejected(self):
        self.store.add_activity(
            self.trip["id"],
            "owner@example.com",
            "Beach walk",
            "2026-12-10T09:00:00",
            "2026-12-10T10:30:00",
        )

        with self.assertRaisesRegex(ValidationError, "overlaps"):
            self.store.add_activity(
                self.trip["id"],
                "owner@example.com",
                "Breakfast",
                "2026-12-10T10:00:00",
                "2026-12-10T11:00:00",
            )

    def test_viewer_cannot_edit_itinerary(self):
        self.store.share_trip(
            self.trip["id"], "owner@example.com", "viewer@example.com", "viewer"
        )

        with self.assertRaisesRegex(ForbiddenError, "cannot edit"):
            self.store.add_activity(
                self.trip["id"],
                "viewer@example.com",
                "Airport transfer",
                "2026-12-10T15:00:00",
                "2026-12-10T16:00:00",
            )


class TravelApiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = ItineraryStore()
        cls.trip = cls.store.create_trip("Japan Cherry Blossom", "owner@example.com")
        cls.store.share_trip(
            cls.trip["id"], "owner@example.com", "editor@example.com", "editor"
        )
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.store))
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def post_activity(self, payload):
        connection = http.client.HTTPConnection("127.0.0.1", self.port)
        body = json.dumps(payload)
        connection.request(
            "POST",
            f"/api/trips/{self.trip['id']}/activities",
            body=body,
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        result = json.loads(response.read())
        status = response.status
        connection.close()
        return status, result

    def test_add_activity_api_route(self):
        status, created = self.post_activity(
            {
                "actor": "editor@example.com",
                "title": "Tokyo National Museum",
                "start": "2026-12-12T10:00:00",
                "end": "2026-12-12T12:00:00",
            }
        )

        self.assertEqual(status, 201)
        self.assertEqual(created["title"], "Tokyo National Museum")
        self.assertEqual(created["start"], "2026-12-12T10:00:00")


if __name__ == "__main__":
    unittest.main()
