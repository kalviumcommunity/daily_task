import threading
import uuid
from datetime import datetime


class TravelError(Exception):
    status_code = 400


class ValidationError(TravelError):
    status_code = 400


class ForbiddenError(TravelError):
    status_code = 403


class NotFoundError(TravelError):
    status_code = 404


class ItineraryStore:
    def __init__(self):
        self.trips = {}
        self.activities = {}
        self.members = {}
        self.lock = threading.Lock()

    def create_trip(self, title, owner):
        if not isinstance(title, str) or not title.strip():
            raise ValidationError("title must be a non-empty string.")
        trip_id = str(uuid.uuid4())
        trip = {"id": trip_id, "title": title.strip(), "owner": owner}
        with self.lock:
            self.trips[trip_id] = trip
            self.activities[trip_id] = []
            self.members[trip_id] = {owner: "owner"}
        return trip

    def share_trip(self, trip_id, owner, member, role):
        if role not in ("editor", "viewer"):
            raise ValidationError("role must be editor or viewer.")
        with self.lock:
            if trip_id not in self.trips:
                raise NotFoundError("Trip was not found.")
            if self.members[trip_id].get(owner) != "owner":
                raise ForbiddenError("Only the trip owner can add collaborators.")
            self.members[trip_id][member] = role

    def add_activity(self, trip_id, actor, title, start, end):
        if not isinstance(title, str) or not title.strip():
            raise ValidationError("title must be a non-empty string.")
        try:
            start_at = datetime.fromisoformat(start)
            end_at = datetime.fromisoformat(end)
        except (TypeError, ValueError) as exc:
            raise ValidationError("start and end must use ISO-8601 format.") from exc
        if end_at <= start_at:
            raise ValidationError("end must be after start.")

        with self.lock:
            if trip_id not in self.trips:
                raise NotFoundError("Trip was not found.")
            role = self.members[trip_id].get(actor)
            if role not in ("owner", "editor"):
                raise ForbiddenError("The actor cannot edit this itinerary.")

            for existing in self.activities[trip_id]:
                if start_at < existing["end"] and end_at > existing["start"]:
                    raise ValidationError(
                        "Activity overlaps another activity in this itinerary."
                    )

            activity = {
                "id": str(uuid.uuid4()),
                "title": title.strip(),
                "start": start_at,
                "end": end_at,
            }
            self.activities[trip_id].append(activity)
            return {
                **activity,
                "start": start,
                "end": end,
            }

    def list_activities(self, trip_id):
        with self.lock:
            if trip_id not in self.trips:
                raise NotFoundError("Trip was not found.")
            return [
                {
                    **item,
                    "start": item["start"].isoformat(),
                    "end": item["end"].isoformat(),
                }
                for item in self.activities[trip_id]
            ]
