"""Unit tests for TransactionService creation, search, status transitions, and summary."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    ReconciliationStatus,
    TransactionStatus,
    TransactionType,
    UserRole,
)
from app.core.exceptions import ConflictError
from app.models.auth import User
from app.schemas.transactions import TransactionCreateRequest, TransactionStatusUpdateRequest
from app.transactions.service import TransactionService


def test_transaction_create_transition_and_summary(db_session: Session) -> None:
    """TransactionService creates, summarizes, and enforces status transitions."""
    user = User(email="tx_u@example.com", username="tx_u", password_hash="h", full_name="TX User")
    db_session.add(user)
    db_session.commit()

    svc = TransactionService(db_session)
    created = svc.create_transaction(
        TransactionCreateRequest(
            customer_user_id=user.id,
            transaction_type=TransactionType.ADJUSTMENT,
            amount=Decimal("100.00"),
            fee_amount=Decimal("2.00"),
            currency=Currency.USD,
            notes="Credit adjustment",
        )
    )
    assert created.net_amount == Decimal("98.00")
    assert created.status == TransactionStatus.COMPLETED.value

    summary = svc.summarize_transactions(
        actor_id=user.id,
        actor_roles=frozenset({UserRole.ADMIN.value}),
    )
    assert summary.total_count == 1
    assert summary.completed_count == 1
    assert summary.total_net_amount == Decimal("98.0000")

    updated = svc.update_transaction_status(
        created.id,
        TransactionStatusUpdateRequest(
            status=TransactionStatus.REVERSED,
            reconciliation_status=ReconciliationStatus.RESOLVED,
        ),
    )
    assert updated.status == TransactionStatus.REVERSED.value

    with pytest.raises(ConflictError):
        svc.update_transaction_status(
            created.id,
            TransactionStatusUpdateRequest(status=TransactionStatus.COMPLETED),
        )
