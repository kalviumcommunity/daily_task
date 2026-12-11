# Day 16 - Queue and background jobs

## Context

This task extends the digital wallet simulator's append-only transaction ledger
and idempotent payments with a background payment-processing queue. The selected
asynchronous task is **`payment.process`**: accept a payment, queue it for
processing, and eventually call the wallet's existing `pay()` operation.

## Job payload

```json
{
  "from_wallet_id": "alice",
  "to_wallet_id": "bob",
  "amount_cents": 2500,
  "idempotency_key": "pay-2026-12-11-001"
}
```

- Monetary values remain integer cents.
- `idempotency_key` is required and is used by both the queue and `WalletService.pay()`.
- The queue stores the canonical SHA-256 hash of the payload to reject key reuse
  with changed details.

## Processing and status

| Status | User-visible meaning |
| --- | --- |
| `queued` | "Payment queued" |
| `processing` | "Payment is being confirmed" |
| `completed` | "Payment completed" with the payment receipt |
| `dead_letter` | "Payment could not be completed" with the final error |

The implementation lives in `day-7-digital-wallet-ci/wallet/jobs.py` and uses
the existing `WalletService.pay()` operation. It is intentionally in-memory,
matching the rest of the Day-7 simulator.

## Retry and backoff policy

- Maximum attempts: 3.
- Backoff after attempt 1: 1 second.
- Backoff after attempt 2: 3 seconds.
- Retryable failures: `TransientPaymentError`, `TimeoutError`, and unexpected
  processor exceptions.
- Permanent failures: `WalletError` subclasses such as insufficient funds,
  missing wallets, validation errors, and idempotency conflicts. These enter
  the dead-letter list immediately; no retry is useful.
- After the third retryable failure, the job moves to `dead_letter`.

## Dead-letter handling

Each dead-letter entry contains the final `PaymentJob`, human-readable failure,
and failure timestamp. Operators or the application can inspect
`get_dead_letters()`, correct the external dependency or payload, and enqueue a
new job. In a production system this list would be durable and would expose
manual retry/replay controls.

## Assumptions

1. The queue and wallet share one process and both are transient.
2. The wallet ledger remains the source of truth for whether a payment occurred.
3. Payments are single-merchant/single-recipient transfers, not batch payments.
4. Retries use at-least-once processing; the wallet idempotency key prevents
   a retry from charging the sender twice.
5. Job IDs are informational; idempotency keys are the replay and deduplication
   boundary.
6. Production deployments would persist queue state and dead letters and run
   multiple workers with database-level locking and unique idempotency constraints.

## Failure case

An overdraft is a permanent failure. Enqueuing `alice -> bob` for 500 cents while
Alice has only 100 cents makes `WalletService.pay()` raise
`InsufficientFundsError`. The job moves immediately to `dead_letter`, records
`attempts=1`, leaves both balances unchanged, and does not append ledger entries.

## How I tested it

Run from the Day-7 project directory:

```powershell
python -m pytest tests/test_jobs.py tests/test_wallet.py -v
```

The focused suite verifies:

- a normal payment is queued and completed,
- repeated enqueue with the same key returns the original job,
- retryable failures wait for 1-second then 3-second backoff and complete,
- a permanent overdraft is dead-lettered after one attempt,
- retry exhaustion creates one dead-letter entry,
- reusing an idempotency key with a different payload raises a conflict.
