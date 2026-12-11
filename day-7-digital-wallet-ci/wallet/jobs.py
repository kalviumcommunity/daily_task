import hashlib
import json
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Callable

from wallet.ledger import (
    IdempotencyConflictError,
    PaymentReceipt,
    ValidationError,
    WalletError,
)


class TransientPaymentError(WalletError):
    """Raised when a payment worker should retry the payment."""


class JobStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    DEAD_LETTER = "dead_letter"


@dataclass(frozen=True)
class PaymentJobPayload:
    from_wallet_id: str
    to_wallet_id: str
    amount_cents: int
    idempotency_key: str

    def as_dict(self) -> dict[str, object]:
        return {
            "from_wallet_id": self.from_wallet_id,
            "to_wallet_id": self.to_wallet_id,
            "amount_cents": self.amount_cents,
            "idempotency_key": self.idempotency_key,
        }


@dataclass(frozen=True)
class PaymentJob:
    job_id: str
    payload: PaymentJobPayload
    status: JobStatus
    attempts: int
    max_attempts: int
    retry_at: str
    last_error: str | None
    receipt: PaymentReceipt | None
    payload_hash: str


@dataclass(frozen=True)
class DeadLetterEntry:
    job: PaymentJob
    failure: str
    failed_at: str


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _payload_hash(payload: PaymentJobPayload) -> str:
    canonical = json.dumps(payload.as_dict(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class PaymentJobQueue:
    """Small in-memory payment queue with retries and an explicit dead-letter list."""

    def __init__(
        self,
        processor: Callable[[PaymentJobPayload], PaymentReceipt],
        max_attempts: int = 3,
        backoff_seconds: tuple[int, ...] = (1, 3),
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_attempts < 1:
            raise ValidationError("max_attempts must be at least one.")
        if len(backoff_seconds) != max_attempts - 1:
            raise ValidationError("backoff_seconds must have max_attempts - 1 values.")
        if any(seconds < 0 for seconds in backoff_seconds):
            raise ValidationError("Backoff seconds cannot be negative.")

        self._processor = processor
        self._max_attempts = max_attempts
        self._backoff_seconds = backoff_seconds
        self._clock = clock or _utc_now
        self._lock = threading.Lock()
        self._pending: deque[str] = deque()
        self._jobs: dict[str, PaymentJob] = {}
        self._jobs_by_key: dict[str, str] = {}
        self._dead_letters: list[DeadLetterEntry] = []

    def enqueue(self, payload: PaymentJobPayload) -> PaymentJob:
        payload_hash = _payload_hash(payload)
        now = _iso(self._clock())

        with self._lock:
            existing_job_id = self._jobs_by_key.get(payload.idempotency_key)
            if existing_job_id is not None:
                existing = self._jobs[existing_job_id]
                if existing.payload_hash != payload_hash:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{payload.idempotency_key}' reused with "
                        "different payment job details."
                    )
                return existing

            job_id = uuid.uuid4().hex[:12]
            job = PaymentJob(
                job_id=job_id,
                payload=payload,
                status=JobStatus.QUEUED,
                attempts=0,
                max_attempts=self._max_attempts,
                retry_at=now,
                last_error=None,
                receipt=None,
                payload_hash=payload_hash,
            )
            self._jobs[job_id] = job
            self._jobs_by_key[payload.idempotency_key] = job_id
            self._pending.append(job_id)
            return job

    def get_job(self, job_id: str) -> PaymentJob:
        with self._lock:
            try:
                return self._jobs[job_id]
            except KeyError as exc:
                raise KeyError(f"Unknown payment job '{job_id}'.") from exc

    def process_due_jobs(self) -> list[PaymentJob]:
        processed: list[PaymentJob] = []
        while True:
            job_id = self._claim_next_due_job()
            if job_id is None:
                return processed
            processed.append(self._process_job(job_id))

    def get_dead_letters(self) -> list[DeadLetterEntry]:
        with self._lock:
            return list(self._dead_letters)

    def _claim_next_due_job(self) -> str | None:
        now = self._clock()
        with self._lock:
            if not self._pending:
                return None

            candidates = len(self._pending)
            for _ in range(candidates):
                job_id = self._pending.popleft()
                job = self._jobs[job_id]
                if job.status not in (JobStatus.QUEUED,):
                    continue
                retry_at = datetime.fromisoformat(job.retry_at)
                if retry_at > now:
                    self._pending.append(job_id)
                    continue

                processing = PaymentJob(
                    job_id=job.job_id,
                    payload=job.payload,
                    status=JobStatus.PROCESSING,
                    attempts=job.attempts,
                    max_attempts=job.max_attempts,
                    retry_at=_iso(now),
                    last_error=job.last_error,
                    receipt=job.receipt,
                    payload_hash=job.payload_hash,
                )
                self._jobs[job_id] = processing
                return job_id
            return None

    def _process_job(self, job_id: str) -> PaymentJob:
        with self._lock:
            job = self._jobs[job_id]
            attempt = job.attempts + 1

        try:
            receipt = self._processor(job.payload)
        except TransientPaymentError as exc:
            return self._record_failure(job_id, attempt, str(exc), retriable=True)
        except TimeoutError as exc:
            return self._record_failure(job_id, attempt, str(exc), retriable=True)
        except WalletError as exc:
            return self._record_failure(job_id, attempt, str(exc), retriable=False)
        except Exception as exc:
            return self._record_failure(job_id, attempt, str(exc), retriable=True)

        now = _iso(self._clock())
        with self._lock:
            completed = PaymentJob(
                job_id=job_id,
                payload=job.payload,
                status=JobStatus.COMPLETED,
                attempts=attempt,
                max_attempts=job.max_attempts,
                retry_at=now,
                last_error=None,
                receipt=receipt,
                payload_hash=job.payload_hash,
            )
            self._jobs[job_id] = completed
            return completed

    def _record_failure(
        self,
        job_id: str,
        attempt: int,
        error: str,
        retriable: bool,
    ) -> PaymentJob:
        now = self._clock()
        with self._lock:
            job = self._jobs[job_id]
            should_retry = retriable and attempt < job.max_attempts

            if should_retry:
                backoff = self._backoff_seconds[attempt - 1]
                retry_at = _iso(now + timedelta(seconds=backoff))
                retried = PaymentJob(
                    job_id=job_id,
                    payload=job.payload,
                    status=JobStatus.QUEUED,
                    attempts=attempt,
                    max_attempts=job.max_attempts,
                    retry_at=retry_at,
                    last_error=error,
                    receipt=None,
                    payload_hash=job.payload_hash,
                )
                self._jobs[job_id] = retried
                self._pending.append(job_id)
                return retried

            retry_at = _iso(now)
            dead = PaymentJob(
                job_id=job_id,
                payload=job.payload,
                status=JobStatus.DEAD_LETTER,
                attempts=attempt,
                max_attempts=job.max_attempts,
                retry_at=retry_at,
                last_error=error,
                receipt=None,
                payload_hash=job.payload_hash,
            )
            self._jobs[job_id] = dead
            self._dead_letters.append(
                DeadLetterEntry(
                    job=dead,
                    failure=error,
                    failed_at=retry_at,
                )
            )
            return dead
