"""Unit tests for ReconciliationBatchRepository, ReconciliationRecordRepository, and schemas."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.orm import Session

from app.core.constants import (
    MerchantStatus,
    ReconciliationStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import ReconciliationBatch, ReconciliationRecord
from app.models.payments_wallets import Payment, Transaction
from app.models.users_merchants import Merchant
from app.repositories.reconciliation import (
    ReconciliationBatchRepository,
    ReconciliationRecordRepository,
)
from app.schemas.reconciliation import ReconciliationRunRequest
from app.security.passwords import hash_password


def test_reconciliation_repositories_and_period_queries(db_session: Session) -> None:
    now = datetime.now(UTC)
    suffix = generate_reference("rc")
    owner = User(
        email=f"rc_owner_{suffix}@example.com",
        username=f"rc_owner_{suffix}",
        password_hash=hash_password("MerchantPass!2026"),
        full_name="Recon Owner",
        is_active=True,
        is_verified=True,
    )
    db_session.add(owner)
    db_session.flush()

    merchant = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Recon Store",
        legal_name="Recon Store LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="recon@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.flush()

    payment = Payment(
        payment_reference=generate_reference("pay"),
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        amount=Decimal("125.00"),
        currency="USD",
        status="captured",
    )
    db_session.add(payment)
    db_session.flush()

    tx_in_window = Transaction(
        transaction_reference=generate_reference("txn"),
        payment_id=payment.id,
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("125.00"),
        fee_amount=Decimal("3.43"),
        net_amount=Decimal("121.57"),
        currency="USD",
        created_at=now - timedelta(hours=1),
    )
    tx_out_of_window = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=owner.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("50.00"),
        currency="USD",
        created_at=now - timedelta(days=10),
    )
    db_session.add_all([tx_in_window, tx_out_of_window])
    db_session.flush()

    batch_repo = ReconciliationBatchRepository(db_session)
    period_txs = batch_repo.list_period_transactions(
        period_start=now - timedelta(hours=2),
        period_end=now,
    )
    assert len(period_txs) == 1
    assert period_txs[0][0].id == tx_in_window.id
    assert period_txs[0][1] == payment.payment_reference

    batch = ReconciliationBatch(
        batch_reference=generate_reference("rcn"),
        period_start=now - timedelta(hours=2),
        period_end=now,
        total_internal_count=1,
        total_gateway_count=1,
        matched_count=0,
        discrepancy_count=1,
        status=ReconciliationStatus.DISCREPANCY.value,
        run_by=owner.id,
    )
    batch_repo.create(batch)

    rec_repo = ReconciliationRecordRepository(db_session)
    rec_repo.create(
        ReconciliationRecord(
            batch_id=batch.id,
            transaction_id=tx_in_window.id,
            payment_reference=payment.payment_reference,
            internal_amount=Decimal("125.00"),
            gateway_amount=Decimal("120.00"),
            status=ReconciliationStatus.DISCREPANCY.value,
            discrepancy_type="amount_mismatch",
        )
    )
    assert rec_repo.count_unresolved_discrepancies(batch.id) == 1

    with pytest.raises(PydanticValidationError):
        ReconciliationRunRequest(period_start=now, period_end=now - timedelta(minutes=5))
