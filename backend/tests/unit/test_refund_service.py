"""Unit tests for RefundService full/partial refunds, caps, and review workflows."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import Currency, MerchantStatus, PaymentStatus, RefundStatus, UserRole
from app.core.exceptions import ConflictError, LimitExceededError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.refunds.service import RefundService
from app.schemas.payments import PaymentInitiateRequest
from app.schemas.refunds import RefundCreateRequest, RefundReviewRequest


def _seed_captured_payment(db: Session) -> tuple[str, User, User]:
    m_user = User(email="rf_m@example.com", username="rf_m", password_hash="h", full_name="M")
    c_user = User(email="rf_c@example.com", username="rf_c", password_hash="h", full_name="C")
    db.add_all([m_user, c_user])
    db.flush()

    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="RefundShop",
        legal_name="RefundShop LLC",
        registration_number=generate_reference("reg"),
        business_category="retail",
        support_email="rf@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db.add(merchant)
    db.commit()

    p_svc = PaymentService(db)
    payment, _ = p_svc.initiate_payment(
        customer_user_id=c_user.id,
        payload=PaymentInitiateRequest(
            merchant_id=merchant.id,
            amount=Decimal("100.00"),
            currency=Currency.USD,
            auto_capture=True,
        ),
    )
    return payment.id, m_user, c_user


def test_partial_then_remaining_refund_and_over_refund_blocked(db_session: Session) -> None:
    """Multiple partial refunds cap at captured amount and transition payment to REFUNDED."""
    payment_id, m_user, _ = _seed_captured_payment(db_session)
    r_svc = RefundService(db_session)
    m_roles = frozenset({UserRole.MERCHANT.value})

    r1 = r_svc.create_refund(
        RefundCreateRequest(payment_id=payment_id, amount=Decimal("40.00"), reason="Item 1 return"),
        actor_id=m_user.id,
        actor_roles=m_roles,
    )
    assert r1.status == RefundStatus.COMPLETED
    assert r1.is_partial is True

    # Over-refund beyond remaining $60 must raise LimitExceededError
    with pytest.raises(LimitExceededError):
        r_svc.create_refund(
            RefundCreateRequest(payment_id=payment_id, amount=Decimal("65.00"), reason="Too much"),
            actor_id=m_user.id,
            actor_roles=m_roles,
        )

    # Refund remaining balance (omitting amount defaults to full remaining $60)
    r2 = r_svc.create_refund(
        RefundCreateRequest(payment_id=payment_id, reason="Final return"),
        actor_id=m_user.id,
        actor_roles=m_roles,
    )
    assert r2.amount == Decimal("60.0000")
    assert r2.status == RefundStatus.COMPLETED

    payment = PaymentService(db_session).payments.get_or_404(payment_id)
    assert payment.status == PaymentStatus.REFUNDED.value
    assert payment.refunded_amount == Decimal("100.0000")


def test_customer_refund_request_reviewed_by_admin(db_session: Session) -> None:
    """Customer refund request remains REQUESTED until approved or rejected by reviewer."""
    payment_id, m_user, c_user = _seed_captured_payment(db_session)
    r_svc = RefundService(db_session)

    req = r_svc.create_refund(
        RefundCreateRequest(payment_id=payment_id, amount=Decimal("25.00"), reason="Damaged box"),
        actor_id=c_user.id,
        actor_roles=frozenset({UserRole.CUSTOMER.value}),
    )
    assert req.status == RefundStatus.REQUESTED

    approved = r_svc.review_refund(
        req.id,
        RefundReviewRequest(decision="approve"),
        reviewer_id=m_user.id,
    )
    assert approved.status == RefundStatus.COMPLETED

    with pytest.raises(ConflictError):
        r_svc.review_refund(
            req.id,
            RefundReviewRequest(decision="reject"),
            reviewer_id=m_user.id,
        )
