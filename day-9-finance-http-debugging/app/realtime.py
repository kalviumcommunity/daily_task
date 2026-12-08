from collections import deque
from dataclasses import dataclass
import json
import threading
import time


@dataclass(frozen=True)
class RealtimeEvent:
    event_id: int
    name: str
    payload: dict

    def to_sse(self) -> str:
        data = json.dumps(self.payload, separators=(",", ":"))
        return f"id: {self.event_id}\nevent: {self.name}\ndata: {data}\n\n"


@dataclass(frozen=True)
class EventBatch:
    stale_cursor: bool
    events: tuple[RealtimeEvent, ...]
    latest_id: int


class EventHub:
    """Thread-safe, bounded event history shared by connected finance clients."""

    def __init__(self, history_limit: int = 256) -> None:
        if history_limit < 1:
            raise ValueError("history_limit must be at least one.")
        self._events: deque[RealtimeEvent] = deque(maxlen=history_limit)
        self._condition = threading.Condition()
        self._latest_id = 0

    @property
    def latest_id(self) -> int:
        with self._condition:
            return self._latest_id

    def publish(self, name: str, payload: dict) -> RealtimeEvent:
        with self._condition:
            self._latest_id += 1
            event = RealtimeEvent(self._latest_id, name, dict(payload))
            self._events.append(event)
            self._condition.notify_all()
            return event

    def _batch_after_locked(self, cursor: int) -> EventBatch:
        if cursor > self._latest_id:
            return EventBatch(True, (), self._latest_id)

        if self._events and cursor < self._events[0].event_id - 1:
            return EventBatch(True, (), self._latest_id)

        return EventBatch(
            False,
            tuple(event for event in self._events if event.event_id > cursor),
            self._latest_id,
        )

    def events_after(self, cursor: int) -> EventBatch:
        with self._condition:
            return self._batch_after_locked(cursor)

    def wait_for_events_after(self, cursor: int, timeout: float) -> EventBatch:
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                batch = self._batch_after_locked(cursor)
                if batch.stale_cursor or batch.events:
                    return batch

                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return batch
                self._condition.wait(remaining)
