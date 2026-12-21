"""Unit tests for WalletRepository atomic optimistic locking and debit aggregations."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import Currency
from app.core.exceptions import ConflictError, InsufficientFundsError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Wallet, WalletTransaction
from app.repositories.wallets import WalletRepository, WalletTransactionRepository


def test_wallet_atomic_adjust_and_optimistic_lock(db_session: Session) -> None:
    """Atomic balance adjustments reject overdrafts and stale version conflicts."""
    user = User(email="wrepo@example.com", username="wrepo", password_hash="h", full_name="W Repo")
    db_session.add(user)
    db_session.flush()

    wallet = Wallet(
        wallet_reference=generate_reference("wal"),
        owner_user_id=user.id,
        currency=Currency.USD.value,
        available_balance=Decimal("100.0000"),
        version=1,
    )
    db_session.add(wallet)
    db_session.commit()

    repo = WalletRepository(db_session)
    updated = repo.atomic_adjust_balance(wallet=wallet, delta=Decimal("-40.0000"))
    db_session.commit()
    assert updated.available_balance == Decimal("60.0000")
    assert updated.version == 2

    with pytest.raises(InsufficientFundsError):
        repo.atomic_adjust_balance(wallet=updated, delta=Decimal("-70.0000"))

    # Simulate stale version conflict
    updated.version = 1
    with pytest.raises(ConflictError):
        repo.atomic_adjust_balance(wallet=updated, delta=Decimal("10.0000"))


def test_wallet_transaction_debit_sums(db_session: Session) -> None:
    """WalletTransactionRepository accurately aggregates 24h and 30d debits."""
    user = User(email="wtx@example.com", username="wtx", password_hash="h", full_name="W TX")
    db_session.add(user)
    db_session.flush()

    wallet = Wallet(
        wallet_reference=generate_reference("wal"),
        owner_user_id=user.id,
        currency=Currency.USD.value,
        available_balance=Decimal("500.0000"),
    )
    db_session.add(wallet)
    db_session.flush()

    db_session.add_all(
        [
            WalletTransaction(
                wallet_id=wallet.id,
                reference=generate_reference("wtx"),
                operation_type="credit",
                amount=Decimal("500.0000"),
                currency="USD",
                balance_before=Decimal("0.0000"),
                balance_after=Decimal("500.0000"),
                description="Top up",
            ),
            WalletTransaction(
                wallet_id=wallet.id,
                reference=generate_reference("wtx"),
                operation_type="debit",
                amount=Decimal("125.0000"),
                currency="USD",
                balance_before=Decimal("500.0000"),
                balance_after=Decimal("375.0000"),
                description="Purchase",
            ),
        ]
    )
    db_session.commit()

    tx_repo = WalletTransactionRepository(db_session)
    assert tx_repo.sum_debits_last_24h(wallet.id) == Decimal("125.0000")
    assert tx_repo.sum_debits_last_30d(wallet.id) == Decimal("125.0000")
