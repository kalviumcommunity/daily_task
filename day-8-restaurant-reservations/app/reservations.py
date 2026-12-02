from dataclasses import dataclass
from datetime import datetime, timedelta
import json
from pathlib import Path
import threading
from typing import Callable, Optional
import uuid


ALLOWED_SLOTS = ("17:30", "19:00", "20:30", "22:00")


@dataclass(frozen=True)
class Table:
    table_id: str
    capacity: int


DEFAULT_TABLES = (
    Table("T1", 2),
    Table("T2", 2),
    Table("T3", 4),
    Table("T4", 4),
    Table("T5", 6),
    Table("T6", 8),
)


class ReservationError(Exception):
    """Base error for reservation domain failures."""

    status_code = 400


class ValidationError(ReservationError):
    status_code = 400


class NotFoundError(ReservationError):
    status_code = 404


class ConflictError(ReservationError):
    status_code = 409


class StoragePermissionError(ReservationError):
    status_code = 500


def parse_slot_datetime(date_str: str, slot_str: str) -> datetime:
    if slot_str not in ALLOWED_SLOTS:
        raise ValidationError(
            f"Unsupported time slot '{slot_str}'. Allowed slots: {', '.join(ALLOWED_SLOTS)}"
        )
    try:
        return datetime.strptime(f"{date_str} {slot_str}", "%Y-%m-%d %H:%M")
    except ValueError as exc:
        raise ValidationError(
            "Invalid date format. Expected YYYY-MM-DD."
        ) from exc


def validate_party_size(party_size: object, max_party_size: int) -> int:
    if isinstance(party_size, bool) or not isinstance(party_size, int):
        raise ValidationError("party_size must be an integer.")
    if party_size < 1:
        raise ValidationError("party_size must be at least 1.")
    if party_size > max_party_size:
        raise ValidationError(
            f"Online reservations support up to {max_party_size} guests; "
            "larger parties must call the host desk."
        )
    return party_size


class ReservationStore:
    """Thread-safe JSON-backed reservation manager."""

    def __init__(
        self,
        data_file: Path,
        max_party_size: int = 8,
        cancellation_cutoff_hours: float = 2.0,
        late_cancel_fee_per_guest: float = 15.0,
        tables: tuple[Table, ...] = DEFAULT_TABLES,
        clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.data_file = Path(data_file)
        self.max_party_size = max_party_size
        self.cancellation_cutoff_hours = cancellation_cutoff_hours
        self.late_cancel_fee_per_guest = late_cancel_fee_per_guest
        self.tables = tables
        self._clock = clock
        self._lock = threading.Lock()
        self._ensure_storage_ready()

    def _ensure_storage_ready(self) -> None:
        try:
            self.data_file.parent.mkdir(parents=True, exist_ok=True)
            if not self.data_file.exists():
                self.data_file.write_text(json.dumps({"reservations": []}, indent=2), encoding="utf-8")
        except PermissionError as exc:
            raise StoragePermissionError(
                f"Permission denied initializing reservation store at {self.data_file}"
            ) from exc

    def _load(self) -> list[dict]:
        try:
            raw = self.data_file.read_text(encoding="utf-8")
            payload = json.loads(raw) if raw.strip() else {"reservations": []}
            return list(payload.get("reservations", []))
        except PermissionError as exc:
            raise StoragePermissionError(
                f"Permission denied reading reservation store at {self.data_file}"
            ) from exc

    def _save(self, reservations: list[dict]) -> None:
        try:
            self.data_file.write_text(
                json.dumps({"reservations": reservations}, indent=2),
                encoding="utf-8",
            )
        except PermissionError as exc:
            raise StoragePermissionError(
                f"Permission denied writing reservation store at {self.data_file}"
            ) from exc

    def _booked_table_ids(
        self, reservations: list[dict], date_str: str, slot_str: str
    ) -> set[str]:
        return {
            item["table_id"]
            for item in reservations
            if item["date"] == date_str
            and item["slot"] == slot_str
            and item["status"] == "confirmed"
        }

    def check_availability(self, date_str: str, slot_str: str, party_size: int) -> dict:
        parse_slot_datetime(date_str, slot_str)
        validated_size = validate_party_size(party_size, self.max_party_size)
        with self._lock:
            reservations = self._load()
        booked = self._booked_table_ids(reservations, date_str, slot_str)
        matching = sorted(
            (
                table
                for table in self.tables
                if table.table_id not in booked and table.capacity >= validated_size
            ),
            key=lambda table: (table.capacity, table.table_id),
        )
        return {
            "date": date_str,
            "slot": slot_str,
            "party_size": validated_size,
            "available": len(matching) > 0,
            "available_tables": [
                {"table_id": table.table_id, "capacity": table.capacity}
                for table in matching
            ],
            "recommended_table": matching[0].table_id if matching else None,
        }

    def create_reservation(
        self, guest_name: str, party_size: int, date_str: str, slot_str: str
    ) -> dict:
        if not isinstance(guest_name, str) or not guest_name.strip():
            raise ValidationError("guest_name must be a non-empty string.")
        parse_slot_datetime(date_str, slot_str)
        validated_size = validate_party_size(party_size, self.max_party_size)

        with self._lock:
            reservations = self._load()
            booked = self._booked_table_ids(reservations, date_str, slot_str)
            matching = sorted(
                (
                    table
                    for table in self.tables
                    if table.table_id not in booked and table.capacity >= validated_size
                ),
                key=lambda table: (table.capacity, table.table_id),
            )
            if not matching:
                raise ConflictError(
                    f"No tables available for party of {validated_size} on {date_str} at {slot_str}."
                )

            chosen = matching[0]
            record = {
                "id": uuid.uuid4().hex[:10],
                "guest_name": guest_name.strip(),
                "party_size": validated_size,
                "date": date_str,
                "slot": slot_str,
                "table_id": chosen.table_id,
                "table_capacity": chosen.capacity,
                "status": "confirmed",
                "cancellation_fee": 0.0,
                "cancelled_at": None,
                "created_at": self._clock().isoformat(timespec="seconds"),
            }
            reservations.append(record)
            self._save(reservations)
            return record

    def list_reservations(
        self, date_str: Optional[str] = None, status: Optional[str] = None
    ) -> list[dict]:
        with self._lock:
            reservations = self._load()
        return [
            item
            for item in reservations
            if (date_str is None or item["date"] == date_str)
            and (status is None or item["status"] == status)
        ]

    def cancel_reservation(self, reservation_id: str) -> dict:
        with self._lock:
            reservations = self._load()
            target = next(
                (item for item in reservations if item["id"] == reservation_id),
                None,
            )
            if target is None:
                raise NotFoundError(f"Reservation '{reservation_id}' not found.")
            if target["status"] != "confirmed":
                raise ConflictError(
                    f"Reservation '{reservation_id}' is already '{target['status']}'."
                )

            now = self._clock()
            slot_dt = parse_slot_datetime(target["date"], target["slot"])
            if now >= slot_dt:
                raise ConflictError(
                    "Cannot cancel a reservation once its dining slot has started."
                )

            cutoff = timedelta(hours=self.cancellation_cutoff_hours)
            if (slot_dt - now) >= cutoff:
                target["status"] = "cancelled_free"
                target["cancellation_fee"] = 0.0
            else:
                target["status"] = "cancelled_late"
                target["cancellation_fee"] = round(
                    target["party_size"] * self.late_cancel_fee_per_guest, 2
                )

            target["cancelled_at"] = now.isoformat(timespec="seconds")
            self._save(reservations)
            return dict(target)
