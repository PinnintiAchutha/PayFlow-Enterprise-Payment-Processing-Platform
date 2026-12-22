"""Unit tests for Wallet, Payment, Idempotency, Transaction, and Refund models."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import Currency, PaymentStatus, RefundStatus, TransactionStatus
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import (
    IdempotencyRecord,
    Payment,
    Refund,
    Transaction,
    Wallet,
    WalletTransaction,
)
from app.models.users_merchants import Merchant


def test_wallet_payment_transaction_and_refund_relationships(db_session: Session) -> None:
    """Wallet, Payment, Transaction, and Refund persist with strict decimal precision."""
    merchant_user = User(
        email="merch@example.com",
        username="merch_user",
        password_hash="hash",
        full_name="Merch User",
    )
    cust_user = User(
        email="cust_pw@example.com",
        username="cust_pw",
        password_hash="hash",
        full_name="Cust User",
    )
    db_session.add_all([merchant_user, cust_user])
    db_session.flush()

    merchant = Merchant(
        owner_user_id=merchant_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="PayShop",
        legal_name="PayShop LLC",
        registration_number="REG-PW-1",
        business_category="retail",
        support_email="payshop@example.com",
    )
    wallet = Wallet(
        wallet_reference=generate_reference("wal"),
        owner_user_id=cust_user.id,
        currency=Currency.USD.value,
        available_balance=Decimal("500.0000"),
    )
    db_session.add_all([merchant, wallet])
    db_session.flush()

    w_tx = WalletTransaction(
        wallet_id=wallet.id,
        reference=generate_reference("wtx"),
        operation_type="credit",
        amount=Decimal("500.0000"),
        currency=Currency.USD.value,
        balance_before=Decimal("0.0000"),
        balance_after=Decimal("500.0000"),
        description="Initial top-up",
    )
    payment = Payment(
        payment_reference=generate_reference("pay"),
        merchant_id=merchant.id,
        customer_user_id=cust_user.id,
        wallet_id=wallet.id,
        amount=Decimal("100.0000"),
        fee_amount=Decimal("2.8000"),
        net_amount=Decimal("97.2000"),
        captured_amount=Decimal("100.0000"),
        status=PaymentStatus.CAPTURED.value,
    )
    db_session.add_all([w_tx, payment])
    db_session.flush()

    tx = Transaction(
        transaction_reference=generate_reference("txn"),
        payment_id=payment.id,
        merchant_id=merchant.id,
        customer_user_id=cust_user.id,
        amount=Decimal("100.0000"),
        fee_amount=Decimal("2.8000"),
        net_amount=Decimal("97.2000"),
        status=TransactionStatus.COMPLETED.value,
    )
    refund = Refund(
        refund_reference=generate_reference("ref"),
        payment_id=payment.id,
        merchant_id=merchant.id,
        requested_by=cust_user.id,
        amount=Decimal("25.0000"),
        currency=Currency.USD.value,
        is_partial=True,
        status=RefundStatus.COMPLETED.value,
        reason="Partial item return",
    )
    idem = IdempotencyRecord(
        actor_id=cust_user.id,
        endpoint="/api/v1/payments",
        idempotency_key="idem-123",
        request_hash="a" * 64,
        response_status_code=201,
        response_body_json="{}",
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    db_session.add_all([tx, refund, idem])
    db_session.commit()

    db_session.refresh(payment)
    assert len(payment.transactions) == 1
    assert len(payment.refunds) == 1
    assert payment.refunds[0].amount == Decimal("25.0000")


def test_wallet_negative_balance_constraint_enforced(db_session: Session) -> None:
    """CheckConstraint prevents negative wallet balances at DB level."""
    user = User(
        email="negwal@example.com",
        username="negwal",
        password_hash="hash",
        full_name="Neg Wal",
    )
    db_session.add(user)
    db_session.flush()

    bad_wallet = Wallet(
        wallet_reference=generate_reference("wal"),
        owner_user_id=user.id,
        currency=Currency.USD.value,
        available_balance=Decimal("-10.0000"),
    )
    db_session.add(bad_wallet)
    with pytest.raises(IntegrityError):
        db_session.commit()
