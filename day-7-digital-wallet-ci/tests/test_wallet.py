import pytest

from wallet import (
    DuplicateWalletError,
    IdempotencyConflictError,
    InsufficientFundsError,
    ValidationError,
    WalletNotFoundError,
    WalletService,
)


def test_create_wallet_and_validation() -> None:
    svc = WalletService()
    assert svc.create_wallet("alice", 5_000) == 5_000
    assert svc.get_balance("alice") == 5_000

    with pytest.raises(DuplicateWalletError):
        svc.create_wallet("alice")

    with pytest.raises(ValidationError):
        svc.create_wallet("bob", -100)

    with pytest.raises(ValidationError):
        svc.create_wallet("", 100)


def test_idempotent_payment_prevents_double_charge() -> None:
    svc = WalletService()
    svc.create_wallet("alice", 10_000)
    svc.create_wallet("bob", 2_000)

    first = svc.pay("alice", "bob", 3_500, idempotency_key="pay-001")
    replay = svc.pay("alice", "bob", 3_500, idempotency_key="pay-001")

    assert first.idempotent_replay is False
    assert replay.idempotent_replay is True
    assert replay.payment_id == first.payment_id
    assert svc.get_balance("alice") == 6_500
    assert svc.get_balance("bob") == 5_500
    assert len(svc.get_ledger("alice")) == 2
    assert len(svc.get_ledger("bob")) == 2


def test_idempotency_conflict_on_payload_mismatch() -> None:
    svc = WalletService()
    svc.create_wallet("alice", 10_000)
    svc.create_wallet("bob", 0)

    svc.pay("alice", "bob", 1_000, idempotency_key="pay-xyz")
    with pytest.raises(IdempotencyConflictError):
        svc.pay("alice", "bob", 2_000, idempotency_key="pay-xyz")


def test_insufficient_funds_does_not_mutate_ledger() -> None:
    svc = WalletService()
    svc.create_wallet("alice", 500)
    svc.create_wallet("bob", 1_000)

    with pytest.raises(InsufficientFundsError):
        svc.pay("alice", "bob", 750, idempotency_key="pay-overdraft")

    assert svc.get_balance("alice") == 500
    assert svc.get_balance("bob") == 1_000
    assert len(svc.get_ledger()) == 2


def test_deposit_idempotency_and_ledger_invariant() -> None:
    svc = WalletService()
    svc.create_wallet("alice", 1_000)
    svc.create_wallet("merchant", 0)

    dep1 = svc.deposit("alice", 4_000, idempotency_key="dep-1")
    dep2 = svc.deposit("alice", 4_000, idempotency_key="dep-1")
    assert dep1.entry_id == dep2.entry_id
    assert svc.get_balance("alice") == 5_000

    svc.pay("alice", "merchant", 1_250, idempotency_key="pay-m1")
    svc.pay("alice", "merchant", 750, idempotency_key="pay-m2")

    assert svc.total_system_balance_cents() == 5_000
    for wallet_id in ("alice", "merchant"):
        entries = svc.get_ledger(wallet_id)
        assert sum(entry.amount_cents for entry in entries) == svc.get_balance(wallet_id)
        assert entries[-1].balance_after_cents == svc.get_balance(wallet_id)


def test_invalid_payment_inputs_and_missing_wallet() -> None:
    svc = WalletService()
    svc.create_wallet("alice", 1_000)

    with pytest.raises(ValidationError):
        svc.pay("alice", "alice", 100, idempotency_key="self-pay")

    with pytest.raises(ValidationError):
        svc.pay("alice", "bob", 0, idempotency_key="zero-pay")

    with pytest.raises(ValidationError):
        svc.pay("alice", "bob", True, idempotency_key="bool-pay")  # type: ignore[arg-type]

    with pytest.raises(WalletNotFoundError):
        svc.pay("alice", "missing", 100, idempotency_key="missing-recipient")
