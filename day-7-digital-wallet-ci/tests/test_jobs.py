from datetime import datetime, timedelta, timezone

import pytest

from wallet import (
    IdempotencyConflictError,
    JobStatus,
    PaymentJobPayload,
    PaymentJobQueue,
    TransientPaymentError,
    WalletService,
)


def test_payment_job_success_and_idempotent_enqueue() -> None:
    wallet = WalletService()
    wallet.create_wallet("alice", 10_000)
    wallet.create_wallet("bob", 0)

    def process(payload: PaymentJobPayload):
        return wallet.pay(
            payload.from_wallet_id,
            payload.to_wallet_id,
            payload.amount_cents,
            payload.idempotency_key,
        )

    queue = PaymentJobQueue(process)
    payload = PaymentJobPayload("alice", "bob", 2_500, "job-pay-001")
    first = queue.enqueue(payload)
    replay = queue.enqueue(payload)

    assert replay.job_id == first.job_id
    processed = queue.process_due_jobs()

    assert processed[0].status is JobStatus.COMPLETED
    assert processed[0].attempts == 1
    assert processed[0].receipt is not None
    assert wallet.get_balance("alice") == 7_500
    assert wallet.get_balance("bob") == 2_500


def test_payment_job_retries_then_completes() -> None:
    now = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc)
    attempts = 0

    def clock():
        return now

    def process(payload: PaymentJobPayload):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise TransientPaymentError("ledger connection unavailable")
        return wallet.pay(
            payload.from_wallet_id,
            payload.to_wallet_id,
            payload.amount_cents,
            payload.idempotency_key,
        )

    wallet = WalletService()
    wallet.create_wallet("alice", 5_000)
    wallet.create_wallet("bob", 0)
    queue = PaymentJobQueue(process, max_attempts=3, backoff_seconds=(1, 3), clock=clock)
    payload = PaymentJobPayload("alice", "bob", 500, "job-retry")
    queue.enqueue(payload)

    first_pass = queue.process_due_jobs()
    assert first_pass[0].status is JobStatus.QUEUED
    assert first_pass[0].attempts == 1

    queue._clock = lambda: now + timedelta(seconds=1)
    second_pass = queue.process_due_jobs()
    assert second_pass[0].status is JobStatus.QUEUED
    assert second_pass[0].attempts == 2

    queue._clock = lambda: now + timedelta(seconds=4)
    third_pass = queue.process_due_jobs()
    assert third_pass[0].status is JobStatus.COMPLETED
    assert third_pass[0].attempts == 3
    assert wallet.get_balance("alice") == 4_500
    assert wallet.get_balance("bob") == 500


def test_permanent_failure_goes_directly_to_dead_letter() -> None:
    wallet = WalletService()
    wallet.create_wallet("alice", 100)
    wallet.create_wallet("bob", 0)

    def process(payload: PaymentJobPayload):
        return wallet.pay(
            payload.from_wallet_id,
            payload.to_wallet_id,
            payload.amount_cents,
            payload.idempotency_key,
        )

    queue = PaymentJobQueue(process)
    payload = PaymentJobPayload("alice", "bob", 500, "job-overdraft")
    job = queue.enqueue(payload)

    processed = queue.process_due_jobs()
    assert processed[0].status is JobStatus.DEAD_LETTER
    assert processed[0].attempts == 1
    assert isinstance(queue.get_dead_letters()[0].job, type(job))
    assert "cannot pay" in queue.get_dead_letters()[0].failure
    assert wallet.get_balance("alice") == 100
    assert wallet.get_balance("bob") == 0


def test_dead_letter_after_retry_limit() -> None:
    def always_transient(payload: PaymentJobPayload):
        raise TransientPaymentError("temporary outage")

    now = datetime(2026, 12, 11, 9, 30, tzinfo=timezone.utc)
    queue = PaymentJobQueue(
        always_transient,
        max_attempts=3,
        backoff_seconds=(1, 3),
        clock=lambda: now,
    )
    job = queue.enqueue(PaymentJobPayload("alice", "bob", 100, "job-dlq"))

    queue.process_due_jobs()
    queue._clock = lambda: now + timedelta(seconds=1)
    queue.process_due_jobs()
    queue._clock = lambda: now + timedelta(seconds=4)
    processed = queue.process_due_jobs()

    assert processed[0].status is JobStatus.DEAD_LETTER
    assert processed[0].attempts == 3
    assert len(queue.get_dead_letters()) == 1
    assert queue.get_dead_letters()[0].job.job_id == job.job_id


def test_job_idempotency_conflict_is_rejected() -> None:
    queue = PaymentJobQueue(
        lambda payload: pytest.fail("processor should not run"),
    )
    queue.enqueue(PaymentJobPayload("alice", "bob", 100, "same-key"))

    with pytest.raises(IdempotencyConflictError):
        queue.enqueue(PaymentJobPayload("alice", "bob", 200, "same-key"))
