"""Unit tests for WalletService credit, debit, transfer, limits, freeze, and statements."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import Currency, UserRole, WalletStatus
from app.core.exceptions import ConflictError, LimitExceededError, ValidationError
from app.models.auth import User
from app.schemas.wallets import (
    WalletCreateRequest,
    WalletOperationRequest,
    WalletStatusUpdateRequest,
    WalletTransferRequest,
)
from app.wallets.service import WalletService


def test_wallet_credit_debit_limits_and_statement(db_session: Session) -> None:
    """WalletService enforces daily/monthly limits and generates accurate statements."""
    u1 = User(email="ws1@example.com", username="ws1", password_hash="h", full_name="WS 1")
    u2 = User(email="ws2@example.com", username="ws2", password_hash="h", full_name="WS 2")
    db_session.add_all([u1, u2])
    db_session.commit()

    svc = WalletService(db_session)
    roles = frozenset({UserRole.CUSTOMER.value})

    w1 = svc.create_wallet(
        owner_user_id=u1.id,
        actor_roles=roles,
        payload=WalletCreateRequest(
            currency=Currency.USD,
            daily_limit=Decimal("300.00"),
            monthly_limit=Decimal("1000.00"),
        ),
    )
    w2 = svc.create_wallet(
        owner_user_id=u2.id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.USD),
    )
    w_eur = svc.create_wallet(
        owner_user_id=u2.id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.EUR),
    )

    svc.credit_wallet(
        w1.id,
        WalletOperationRequest(amount=Decimal("500.00"), description="Payroll deposit"),
        actor_id=u1.id,
        actor_roles=roles,
    )
    svc.debit_wallet(
        w1.id,
        WalletOperationRequest(amount=Decimal("200.00"), description="Purchase 1"),
        actor_id=u1.id,
        actor_roles=roles,
    )

    # Exceeds $300 daily limit (200 + 150 = 350)
    with pytest.raises(LimitExceededError):
        svc.debit_wallet(
            w1.id,
            WalletOperationRequest(amount=Decimal("150.00"), description="Purchase 2"),
            actor_id=u1.id,
            actor_roles=roles,
        )

    # Transfer $75 from w1 to w2 (within remaining $100 daily limit)
    debit_tx, credit_tx = svc.transfer(
        WalletTransferRequest(
            source_wallet_id=w1.id,
            destination_wallet_id=w2.id,
            amount=Decimal("75.00"),
            description="Split bill",
        ),
        actor_id=u1.id,
        actor_roles=roles,
    )
    assert debit_tx.balance_after == Decimal("225.0000")
    assert credit_tx.balance_after == Decimal("75.0000")

    # Cross-currency transfer rejected
    with pytest.raises(ValidationError):
        svc.transfer(
            WalletTransferRequest(
                source_wallet_id=w1.id,
                destination_wallet_id=w_eur.id,
                amount=Decimal("10.00"),
            ),
            actor_id=u1.id,
            actor_roles=roles,
        )

    stmt = svc.generate_statement(w1.id, actor_id=u1.id, actor_roles=roles)
    assert stmt.total_credits == Decimal("500.0000")
    assert stmt.total_debits == Decimal("275.0000")
    assert stmt.closing_balance == Decimal("225.0000")

    # Freezing wallet blocks further transactions
    svc.update_status(w1.id, WalletStatusUpdateRequest(status=WalletStatus.FROZEN))
    with pytest.raises(ConflictError):
        svc.debit_wallet(
            w1.id,
            WalletOperationRequest(amount=Decimal("10.00"), description="While frozen"),
            actor_id=u1.id,
            actor_roles=roles,
        )
