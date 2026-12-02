import hashlib
import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone


class WalletError(Exception):
    """Base domain error for the digital wallet simulator."""


class ValidationError(WalletError):
    """Raised when input arguments violate wallet constraints."""


class DuplicateWalletError(WalletError):
    """Raised when attempting to create a wallet ID that already exists."""


class WalletNotFoundError(WalletError):
    """Raised when referencing a non-existent wallet."""


class InsufficientFundsError(WalletError):
    """Raised when a debit or payment exceeds available balance."""


class IdempotencyConflictError(WalletError):
    """Raised when an idempotency key is reused with a different payload."""


@dataclass(frozen=True)
class LedgerEntry:
    """Immutable append-only ledger entry for a single wallet mutation."""

    entry_id: str
    wallet_id: str
    kind: str
    amount_cents: int
    balance_after_cents: int
    idempotency_key: str
    counterparty_wallet_id: str | None
    created_at: str


@dataclass(frozen=True)
class PaymentReceipt:
    """Result returned for a payment or an idempotent payment replay."""

    payment_id: str
    from_wallet_id: str
    to_wallet_id: str
    amount_cents: int
    idempotency_key: str
    sender_balance_cents: int
    recipient_balance_cents: int
    idempotent_replay: bool
    created_at: str


def _validate_positive_cents(amount_cents: object, field: str = "amount_cents") -> int:
    if isinstance(amount_cents, bool) or not isinstance(amount_cents, int):
        raise ValidationError(f"{field} must be an integer number of cents.")
    if amount_cents <= 0:
        raise ValidationError(f"{field} must be greater than zero.")
    return amount_cents


def _validate_non_empty_str(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} must be a non-empty string.")
    return value.strip()


def _hash_payload(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


class WalletService:
    """Thread-safe digital wallet with append-only ledger and idempotent payments."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._balances: dict[str, int] = {}
        self._ledger: list[LedgerEntry] = []
        self._deposits: dict[str, tuple[str, LedgerEntry]] = {}
        self._payments: dict[str, tuple[str, PaymentReceipt]] = {}

    def create_wallet(self, wallet_id: str, initial_balance_cents: int = 0) -> int:
        clean_id = _validate_non_empty_str(wallet_id, "wallet_id")
        if isinstance(initial_balance_cents, bool) or not isinstance(initial_balance_cents, int):
            raise ValidationError("initial_balance_cents must be an integer.")
        if initial_balance_cents < 0:
            raise ValidationError("initial_balance_cents cannot be negative.")

        with self._lock:
            if clean_id in self._balances:
                raise DuplicateWalletError(f"Wallet '{clean_id}' already exists.")
            self._balances[clean_id] = initial_balance_cents
            if initial_balance_cents > 0:
                self._ledger.append(
                    LedgerEntry(
                        entry_id=uuid.uuid4().hex[:12],
                        wallet_id=clean_id,
                        kind="opening_credit",
                        amount_cents=initial_balance_cents,
                        balance_after_cents=initial_balance_cents,
                        idempotency_key=f"opening:{clean_id}",
                        counterparty_wallet_id=None,
                        created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    )
                )
            return initial_balance_cents

    def get_balance(self, wallet_id: str) -> int:
        clean_id = _validate_non_empty_str(wallet_id, "wallet_id")
        with self._lock:
            if clean_id not in self._balances:
                raise WalletNotFoundError(f"Wallet '{clean_id}' not found.")
            return self._balances[clean_id]

    def get_ledger(self, wallet_id: str | None = None) -> list[LedgerEntry]:
        with self._lock:
            if wallet_id is None:
                return list(self._ledger)
            clean_id = _validate_non_empty_str(wallet_id, "wallet_id")
            if clean_id not in self._balances:
                raise WalletNotFoundError(f"Wallet '{clean_id}' not found.")
            return [entry for entry in self._ledger if entry.wallet_id == clean_id]

    def deposit(self, wallet_id: str, amount_cents: int, idempotency_key: str) -> LedgerEntry:
        clean_id = _validate_non_empty_str(wallet_id, "wallet_id")
        clean_key = _validate_non_empty_str(idempotency_key, "idempotency_key")
        amount = _validate_positive_cents(amount_cents)
        payload_hash = _hash_payload({"op": "deposit", "wallet_id": clean_id, "amount": amount})

        with self._lock:
            existing = self._deposits.get(clean_key)
            if existing is not None:
                recorded_hash, entry = existing
                if recorded_hash != payload_hash:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{clean_key}' reused with different deposit details."
                    )
                return entry

            if clean_id not in self._balances:
                raise WalletNotFoundError(f"Wallet '{clean_id}' not found.")

            new_balance = self._balances[clean_id] + amount
            self._balances[clean_id] = new_balance
            entry = LedgerEntry(
                entry_id=uuid.uuid4().hex[:12],
                wallet_id=clean_id,
                kind="deposit",
                amount_cents=amount,
                balance_after_cents=new_balance,
                idempotency_key=clean_key,
                counterparty_wallet_id=None,
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
            self._ledger.append(entry)
            self._deposits[clean_key] = (payload_hash, entry)
            return entry

    def pay(
        self,
        from_wallet_id: str,
        to_wallet_id: str,
        amount_cents: int,
        idempotency_key: str,
    ) -> PaymentReceipt:
        sender = _validate_non_empty_str(from_wallet_id, "from_wallet_id")
        recipient = _validate_non_empty_str(to_wallet_id, "to_wallet_id")
        clean_key = _validate_non_empty_str(idempotency_key, "idempotency_key")
        amount = _validate_positive_cents(amount_cents)
        if sender == recipient:
            raise ValidationError("Cannot transfer funds to the same wallet.")

        payload_hash = _hash_payload(
            {
                "op": "pay",
                "from_wallet_id": sender,
                "to_wallet_id": recipient,
                "amount_cents": amount,
            }
        )

        with self._lock:
            existing = self._payments.get(clean_key)
            if existing is not None:
                recorded_hash, original = existing
                if recorded_hash != payload_hash:
                    raise IdempotencyConflictError(
                        f"Idempotency key '{clean_key}' reused with different payment details."
                    )
                return PaymentReceipt(
                    payment_id=original.payment_id,
                    from_wallet_id=original.from_wallet_id,
                    to_wallet_id=original.to_wallet_id,
                    amount_cents=original.amount_cents,
                    idempotency_key=original.idempotency_key,
                    sender_balance_cents=original.sender_balance_cents,
                    recipient_balance_cents=original.recipient_balance_cents,
                    idempotent_replay=True,
                    created_at=original.created_at,
                )

            if sender not in self._balances:
                raise WalletNotFoundError(f"Sender wallet '{sender}' not found.")
            if recipient not in self._balances:
                raise WalletNotFoundError(f"Recipient wallet '{recipient}' not found.")
            if self._balances[sender] < amount:
                raise InsufficientFundsError(
                    f"Wallet '{sender}' has {self._balances[sender]} cents; "
                    f"cannot pay {amount} cents."
                )

            now = datetime.now(timezone.utc).isoformat(timespec="seconds")
            payment_id = uuid.uuid4().hex[:12]

            sender_after = self._balances[sender] - amount
            recipient_after = self._balances[recipient] + amount
            self._balances[sender] = sender_after
            self._balances[recipient] = recipient_after

            self._ledger.append(
                LedgerEntry(
                    entry_id=f"{payment_id}-out",
                    wallet_id=sender,
                    kind="transfer_out",
                    amount_cents=-amount,
                    balance_after_cents=sender_after,
                    idempotency_key=clean_key,
                    counterparty_wallet_id=recipient,
                    created_at=now,
                )
            )
            self._ledger.append(
                LedgerEntry(
                    entry_id=f"{payment_id}-in",
                    wallet_id=recipient,
                    kind="transfer_in",
                    amount_cents=amount,
                    balance_after_cents=recipient_after,
                    idempotency_key=clean_key,
                    counterparty_wallet_id=sender,
                    created_at=now,
                )
            )

            receipt = PaymentReceipt(
                payment_id=payment_id,
                from_wallet_id=sender,
                to_wallet_id=recipient,
                amount_cents=amount,
                idempotency_key=clean_key,
                sender_balance_cents=sender_after,
                recipient_balance_cents=recipient_after,
                idempotent_replay=False,
                created_at=now,
            )
            self._payments[clean_key] = (payload_hash, receipt)
            return receipt

    def total_system_balance_cents(self) -> int:
        with self._lock:
            return sum(self._balances.values())
