"""Unit tests for payment schemas and Payment/Transaction/Refund repositories."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.core.constants import Currency, PaymentStatus, RefundStatus, TransactionStatus
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.payments_wallets import Payment, Refund, Transaction
from app.models.users_merchants import Merchant
from app.repositories.payments import PaymentRepository, RefundRepository, TransactionRepository
from app.schemas.payments import PaymentInitiateRequest


def test_payment_initiate_schema_rejects_float_and_negative() -> None:
    """PaymentInitiateRequest enforces Decimal/str positive amounts and rejects floats."""
    with pytest.raises(ValidationError):
        PaymentInitiateRequest(merchant_id="m" * 20, amount=10.50)  # type: ignore[arg-type]

    with pytest.raises(ValidationError):
        PaymentInitiateRequest(merchant_id="m" * 20, amount=Decimal("0"))

    valid = PaymentInitiateRequest(
        merchant_id="m" * 20,
        amount=Decimal("49.99"),
        currency=Currency.USD,
    )
    assert valid.amount == Decimal("49.99")


def test_payment_transaction_and_refund_repositories(db_session: Session) -> None:
    """Repositories filter payments, transactions, and sum active refunds accurately."""
    u_merch = User(email="pr_m@example.com", username="pr_m", password_hash="h", full_name="M")
    u_cust = User(email="pr_c@example.com", username="pr_c", password_hash="h", full_name="C")
    db_session.add_all([u_merch, u_cust])
    db_session.flush()

    merchant = Merchant(
        owner_user_id=u_merch.id,
        merchant_code=generate_reference("mrc"),
        business_name="RepoShop",
        legal_name="RepoShop Inc",
        registration_number="REG-REPO-1",
        business_category="retail",
        support_email="repo@example.com",
    )
    db_session.add(merchant)
    db_session.flush()

    p = Payment(
        payment_reference="pay_repo_001",
        merchant_id=merchant.id,
        customer_user_id=u_cust.id,
        amount=Decimal("200.0000"),
        fee_amount=Decimal("5.3000"),
        net_amount=Decimal("194.7000"),
        captured_amount=Decimal("200.0000"),
        status=PaymentStatus.CAPTURED.value,
        description="Annual subscription",
    )
    db_session.add(p)
    db_session.flush()

    t = Transaction(
        transaction_reference="txn_repo_001",
        payment_id=p.id,
        merchant_id=merchant.id,
        customer_user_id=u_cust.id,
        amount=Decimal("200.0000"),
        fee_amount=Decimal("5.3000"),
        net_amount=Decimal("194.7000"),
        status=TransactionStatus.COMPLETED.value,
    )
    r1 = Refund(
        refund_reference="ref_1",
        payment_id=p.id,
        merchant_id=merchant.id,
        requested_by=u_cust.id,
        amount=Decimal("40.0000"),
        currency="USD",
        is_partial=True,
        status=RefundStatus.COMPLETED.value,
        reason="Partial credit",
    )
    r2 = Refund(
        refund_reference="ref_2",
        payment_id=p.id,
        merchant_id=merchant.id,
        requested_by=u_cust.id,
        amount=Decimal("25.0000"),
        currency="USD",
        is_partial=True,
        status=RefundStatus.REJECTED.value,
        reason="Rejected request",
    )
    db_session.add_all([t, r1, r2])
    db_session.commit()

    p_repo = PaymentRepository(db_session)
    found_p, total_p = p_repo.search_payments(merchant_id=merchant.id, query="subscription")
    assert total_p == 1
    assert found_p[0].payment_reference == "pay_repo_001"

    t_repo = TransactionRepository(db_session)
    found_t, total_t = t_repo.search_transactions(merchant_id=merchant.id, settled=False)
    assert total_t == 1
    assert found_t[0].transaction_reference == "txn_repo_001"

    r_repo = RefundRepository(db_session)
    assert r_repo.total_refunded_for_payment(p.id) == Decimal("40.0000")
