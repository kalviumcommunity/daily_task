import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    """Runtime settings loaded from environment variables."""

    host: str
    port: int
    data_file: Path
    log_file: Path
    max_party_size: int
    cancellation_cutoff_hours: float
    late_cancel_fee_per_guest: float
    admin_token: str | None = None

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            host=os.environ.get("RESERVATION_HOST", "127.0.0.1"),
            port=int(os.environ.get("RESERVATION_PORT", "8085")),
            data_file=Path(
                os.environ.get("RESERVATION_DATA_FILE", str(BASE_DIR / "data" / "reservations.json"))
            ),
            log_file=Path(
                os.environ.get("RESERVATION_LOG_FILE", str(BASE_DIR / "logs" / "reservation.log"))
            ),
            max_party_size=int(os.environ.get("MAX_PARTY_SIZE", "8")),
            cancellation_cutoff_hours=float(os.environ.get("CANCELLATION_CUTOFF_HOURS", "2.0")),
            late_cancel_fee_per_guest=float(os.environ.get("LATE_CANCEL_FEE_PER_GUEST", "15.0")),
            admin_token=os.environ.get("RESERVATION_ADMIN_TOKEN") or None,
        )
