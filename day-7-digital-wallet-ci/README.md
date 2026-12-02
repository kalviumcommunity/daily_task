# Day 7 — CI Pipeline & Digital Wallet Simulator

A Python digital wallet simulator featuring an **append-only transaction ledger** and **idempotent payments**, protected by a **GitHub Actions CI pipeline** (`.github/workflows/day7-digital-wallet-ci.yml`) that runs dependency installation, linting, and unit tests on every `push` and `pull_request`.

## Setup & Local Run

Requires Python 3.11+ (`pytest` for tests; `ruff` for linting in CI).

```bash
cd day-7-digital-wallet-ci
pip install -r requirements-dev.txt
ruff check .
pytest tests -v
```

### Core Behavior

- **Append-only ledger** (`wallet/ledger.py`): Every opening credit, deposit, and transfer appends immutable `LedgerEntry` records (`transfer_out` + `transfer_in` pairs) under a `threading.Lock`.
- **Idempotent payments** (`WalletService.pay`): Stores a SHA-256 hash of `(from_wallet_id, to_wallet_id, amount_cents)` keyed by `idempotency_key`.
  - Retrying with the same key and payload returns the original `PaymentReceipt` with `idempotent_replay=True` without charging twice.
  - Reusing the same key with a different payload raises `IdempotencyConflictError`.
- **Balance & input safety**: Rejects non-integer/boolean/non-positive amounts, self-transfers, missing wallets, and overdrafts without mutating balances or ledger history.

## CI Pipeline (`.github/workflows/day7-digital-wallet-ci.yml`)

- **Triggers**: `push` and `pull_request` (when `day-7-digital-wallet-ci/**` or the workflow file changes), plus `workflow_dispatch`.
- **Steps**:
  1. Checks out the repo and sets up Python 3.11 with `pip` caching.
  2. Installs `requirements-dev.txt` (`pytest`, `ruff`).
  3. Runs `ruff check .` and `python -m compileall -q wallet tests scripts`.
  4. Runs `pytest tests -v`.

### How the Pipeline Blocks Bad Changes

When a pull request or push introduces a syntax error, lint violation (`E`, `F`, `I`, `W`), or failing ledger/idempotency test, the failing step exits non-zero. GitHub Actions marks the `Lint & Test Digital Wallet` (`lint-and-test`) status check as failed, preventing merge into `main` when branch protection requires passing status checks.

## Failure Case Demonstrated

`scripts/demo_failing_ci.py` simulates a buggy PR that disables the `idempotency_key` replay check (`existing = None`) inside `WalletService.pay()` in a temporary copy and runs `pytest tests -v`:

- `test_idempotent_payment_prevents_double_charge` **FAILS** because a retried payment double-debits Alice (`3000` cents remaining instead of `6500`) and returns `idempotent_replay=False`.
- `test_idempotency_conflict_on_payload_mismatch` **FAILS** because reusing an `idempotency_key` for a different amount no longer raises `IdempotencyConflictError`.
- `pytest` exits with code `1`, blocking the bad change in CI while keeping `main` clean.

```bash
python day-7-digital-wallet-ci/scripts/demo_failing_ci.py
```

## Assumptions

1. All monetary values are represented as integer cents (`amount_cents`) to avoid floating-point precision drift.
2. Ledger state is modeled in memory with a process-local `threading.Lock`; production persistence would back the same idempotency-key constraint with a database unique index.
3. Branch protection on `main` is configured in GitHub repository settings to require the `Lint & Test Digital Wallet` check before merging.

## How the Result Was Tested

- `python -m pytest day-7-digital-wallet-ci/tests -v`: **6 passed** in `0.06s`.
- `python day-7-digital-wallet-ci/scripts/demo_failing_ci.py`: confirmed **2 failed, 4 passed** and `pytest` exited with code `1` on the simulated idempotency regression.
- `python -m compileall -q` and line-length check (`<= 100` chars) passed across all Python files; `yaml.safe_load` confirmed `.github/workflows/day7-digital-wallet-ci.yml` is valid YAML.
- Note: `ruff` was not preinstalled in the local offline environment, so `ruff check .` executes in the GitHub Actions runner upon push/PR.
