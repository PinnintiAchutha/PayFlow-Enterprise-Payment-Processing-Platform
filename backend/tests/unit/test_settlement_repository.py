"""Unit tests for SettlementRepository queries and settlement schemas."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import (
    MerchantStatus,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.finance_compliance import Settlement, SettlementItem
from app.models.payments_wallets import Transaction
from app.models.users_merchants import Merchant
from app.repositories.settlements import SettlementItemRepository, SettlementRepository
from app.schemas.settlements import SettlementScheduleRequest
from app.security.passwords import hash_password


def _seed_merchant(db: Session) -> tuple[Merchant, User]:
    suffix = generate_reference("st")
    owner = User(
        email=f"set_owner_{suffix}@example.com",
        username=f"set_owner_{suffix}",
        password_hash=hash_password("MerchantPass!2026"),
        full_name="Settlement Merchant",
        is_active=True,
        is_verified=True,
    )
    db.add(owner)
    db.flush()
    merchant = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Settlement Co",
        legal_name="Settlement Co LLC",
        registration_number=f"REG-{suffix}",
        business_category="retail",
        support_email="ops@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db.add(merchant)
    db.flush()
    return merchant, owner


def test_list_unsettled_eligible_transactions_and_summary(db_session: Session) -> None:
    merchant, customer = _seed_merchant(db_session)
    now = datetime.now(UTC)

    eligible_pay = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=customer.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("200.00"),
        fee_amount=Decimal("5.30"),
        net_amount=Decimal("194.70"),
        currency="USD",
        settled=False,
        created_at=now - timedelta(hours=2),
    )
    eligible_refund = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=customer.id,
        transaction_type=TransactionType.REFUND.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("20.00"),
        fee_amount=Decimal("0.00"),
        net_amount=Decimal("20.00"),
        currency="USD",
        settled=False,
        created_at=now - timedelta(hours=1),
    )
    already_settled = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=customer.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.COMPLETED.value,
        amount=Decimal("100.00"),
        fee_amount=Decimal("2.80"),
        net_amount=Decimal("97.20"),
        currency="USD",
        settled=True,
    )
    pending_pay = Transaction(
        transaction_reference=generate_reference("txn"),
        merchant_id=merchant.id,
        customer_user_id=customer.id,
        transaction_type=TransactionType.PAYMENT.value,
        status=TransactionStatus.PENDING.value,
        amount=Decimal("50.00"),
        fee_amount=Decimal("0.00"),
        net_amount=Decimal("0.00"),
        currency="USD",
        settled=False,
    )
    db_session.add_all([eligible_pay, eligible_refund, already_settled, pending_pay])
    db_session.flush()

    repo = SettlementRepository(db_session)
    eligible = repo.list_unsettled_eligible_transactions(
        merchant_id=merchant.id,
        currency="USD",
    )
    assert [tx.id for tx in eligible] == [eligible_pay.id, eligible_refund.id]

    cutoff_filtered = repo.list_unsettled_eligible_transactions(
        merchant_id=merchant.id,
        currency="USD",
        cutoff_at=now - timedelta(minutes=90),
    )
    assert [tx.id for tx in cutoff_filtered] == [eligible_pay.id]

    batch = Settlement(
        settlement_reference=generate_reference("stl"),
        merchant_id=merchant.id,
        currency="USD",
        gross_amount=Decimal("200.00"),
        fee_amount=Decimal("5.30"),
        refund_deductions=Decimal("20.00"),
        net_payout_amount=Decimal("174.70"),
        status=SettlementStatus.SETTLED.value,
        scheduled_for=now,
        settled_at=now,
        payout_reference=generate_reference("payo"),
    )
    repo.create(batch)

    item_repo = SettlementItemRepository(db_session)
    item = SettlementItem(
        settlement_id=batch.id,
        transaction_id=eligible_pay.id,
        amount=eligible_pay.amount,
        fee_amount=eligible_pay.fee_amount,
        net_amount=eligible_pay.net_amount,
    )
    item_repo.create(item)

    fetched = repo.get_with_items(batch.id)
    assert fetched is not None
    assert len(fetched.items) == 1

    # Duplicate transaction settlement blocked by unique constraint
    db_session.add(
        SettlementItem(
            settlement_id=batch.id,
            transaction_id=eligible_pay.id,
            amount=eligible_pay.amount,
            fee_amount=eligible_pay.fee_amount,
            net_amount=eligible_pay.net_amount,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    req = SettlementScheduleRequest(merchant_id=merchant.id)
    assert req.currency.value == "USD"
