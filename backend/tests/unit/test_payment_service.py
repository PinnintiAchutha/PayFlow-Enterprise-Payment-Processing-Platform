"""Unit tests for PaymentService authorization, capture, cancel, and idempotency."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import Currency, MerchantStatus, PaymentStatus, UserRole
from app.core.exceptions import ComplianceViolationError, IdempotencyConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.models.auth import User
from app.models.users_merchants import Merchant
from app.payments.service import PaymentService
from app.schemas.payments import (
    PaymentCancelRequest,
    PaymentCaptureRequest,
    PaymentInitiateRequest,
)


def _setup_verified_merchant_and_customer(db: Session) -> tuple[Merchant, User]:
    m_user = User(email="ps_m@example.com", username="ps_m", password_hash="h", full_name="M")
    c_user = User(email="ps_c@example.com", username="ps_c", password_hash="h", full_name="C")
    db.add_all([m_user, c_user])
    db.flush()

    merchant = Merchant(
        owner_user_id=m_user.id,
        merchant_code=generate_reference("mrc"),
        business_name="PayEngine Store",
        legal_name="PayEngine Store LLC",
        registration_number=generate_reference("reg"),
        business_category="ecommerce",
        support_email="ops@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db.add(merchant)
    db.commit()
    return merchant, c_user


def test_auto_capture_and_idempotency_replay(db_session: Session) -> None:
    """Auto-capture calculates fees, records transaction, and replays idempotently."""
    merchant, customer = _setup_verified_merchant_and_customer(db_session)
    svc = PaymentService(db_session)

    req = PaymentInitiateRequest(
        merchant_id=merchant.id,
        amount=Decimal("100.00"),
        currency=Currency.USD,
        auto_capture=True,
        description="Order #1001",
    )
    res1, replayed1 = svc.initiate_payment(
        customer_user_id=customer.id,
        payload=req,
        idempotency_key="idem-pay-1",
    )
    assert replayed1 is False
    assert res1.status == PaymentStatus.CAPTURED
    assert res1.fee_amount == Decimal("2.8000")
    assert res1.net_amount == Decimal("97.2000")

    res2, replayed2 = svc.initiate_payment(
        customer_user_id=customer.id,
        payload=req,
        idempotency_key="idem-pay-1",
    )
    assert replayed2 is True
    assert res2.payment_reference == res1.payment_reference

    with pytest.raises(IdempotencyConflictError):
        svc.initiate_payment(
            customer_user_id=customer.id,
            payload=PaymentInitiateRequest(
                merchant_id=merchant.id,
                amount=Decimal("250.00"),
                currency=Currency.USD,
            ),
            idempotency_key="idem-pay-1",
        )


def test_delayed_partial_capture_and_cancel_flows(db_session: Session) -> None:
    """Authorized payments support partial capture or cancellation."""
    merchant, customer = _setup_verified_merchant_and_customer(db_session)
    svc = PaymentService(db_session)

    auth_only, _ = svc.initiate_payment(
        customer_user_id=customer.id,
        payload=PaymentInitiateRequest(
            merchant_id=merchant.id,
            amount=Decimal("200.00"),
            auto_capture=False,
        ),
    )
    assert auth_only.status == PaymentStatus.AUTHORIZED
    assert auth_only.captured_amount == Decimal("0.0000")

    with pytest.raises(ValidationError):
        svc.capture_payment(
            auth_only.id,
            PaymentCaptureRequest(amount=Decimal("250.00")),
            actor_id=merchant.owner_user_id,
            actor_roles=frozenset({UserRole.MERCHANT.value}),
        )

    captured = svc.capture_payment(
        auth_only.id,
        PaymentCaptureRequest(amount=Decimal("150.00")),
        actor_id=merchant.owner_user_id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    assert captured.status == PaymentStatus.CAPTURED
    assert captured.captured_amount == Decimal("150.0000")

    # Initiate another auth-only payment and cancel it
    auth_two, _ = svc.initiate_payment(
        customer_user_id=customer.id,
        payload=PaymentInitiateRequest(
            merchant_id=merchant.id,
            amount=Decimal("80.00"),
            auto_capture=False,
        ),
    )
    cancelled = svc.cancel_payment(
        auth_two.id,
        PaymentCancelRequest(reason="Customer cancelled order"),
        actor_id=customer.id,
        actor_roles=frozenset({UserRole.CUSTOMER.value}),
    )
    assert cancelled.status == PaymentStatus.CANCELLED


def test_unverified_merchant_and_gateway_decline(db_session: Session) -> None:
    """Unverified merchants are blocked; gateway declines persist FAILED status cleanly."""
    merchant, customer = _setup_verified_merchant_and_customer(db_session)
    svc = PaymentService(db_session)

    declined, _ = svc.initiate_payment(
        customer_user_id=customer.id,
        payload=PaymentInitiateRequest(
            merchant_id=merchant.id,
            amount=Decimal("50.00"),
            simulate_outcome="decline",
        ),
    )
    assert declined.status == PaymentStatus.FAILED
    assert declined.failure_code == "SIM_DO_NOT_HONOR"

    merchant.status = MerchantStatus.PENDING_VERIFICATION.value
    db_session.commit()

    with pytest.raises(ComplianceViolationError):
        svc.initiate_payment(
            customer_user_id=customer.id,
            payload=PaymentInitiateRequest(
                merchant_id=merchant.id,
                amount=Decimal("50.00"),
            ),
        )
