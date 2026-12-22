"""Unit tests for MerchantService onboarding and KYC verification workflow."""

from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.core.constants import Currency, MerchantStatus, UserRole
from app.core.exceptions import AuthorizationError, ConflictError, ValidationError
from app.merchants.service import MerchantService
from app.models.auth import User
from app.schemas.users_merchants import (
    MerchantRegisterRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
)


def _seed_user(db: Session, name: str) -> User:
    user = User(
        email=f"{name}@example.com",
        username=name,
        password_hash="hashed",
        full_name=name.title(),
    )
    db.add(user)
    db.commit()
    return user


def test_merchant_registration_and_kyc_approval_flow(db_session: Session) -> None:
    """Merchant moves from pending -> under_review -> verified with masked payout account."""
    owner = _seed_user(db_session, "m_owner")
    reviewer = _seed_user(db_session, "m_reviewer")
    svc = MerchantService(db_session)

    merchant = svc.register_merchant(
        owner.id,
        MerchantRegisterRequest(
            business_name="Nova Store",
            legal_name="Nova Retail Group LLC",
            registration_number="REG-550011",
            business_category="ecommerce",
            support_email="support@example.com",
            settlement_currency=Currency.USD,
            simulated_payout_account="SIM-ACCT-99887766",
        ),
    )
    assert merchant.status == MerchantStatus.PENDING_VERIFICATION.value
    resp = svc.to_merchant_response(merchant)
    assert resp.simulated_payout_account_masked == "*************7766"

    # Duplicate registration number blocked
    with pytest.raises(ConflictError):
        svc.register_merchant(
            owner.id,
            MerchantRegisterRequest(
                business_name="Duplicate",
                legal_name="Dup LLC",
                registration_number="REG-550011",
                business_category="retail",
                support_email="dup@example.com",
            ),
        )

    # Cannot approve before submission
    with pytest.raises(ConflictError):
        svc.review_verification(
            merchant.id,
            MerchantVerificationDecisionRequest(decision="approve"),
            reviewer_id=reviewer.id,
        )

    # Submit for verification
    merchant, review = svc.submit_for_verification(
        merchant.id,
        MerchantVerificationSubmitRequest(notes="Ready for review"),
        actor_id=owner.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    assert merchant.status == MerchantStatus.UNDER_REVIEW.value
    assert review.decision == "submitted"

    # Approve with custom fee tier
    merchant, decision_review = svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(
            decision="approve",
            notes="Verified cleanly",
            custom_fee_rate=Decimal("0.0190"),
            custom_fixed_fee=Decimal("0.25"),
        ),
        reviewer_id=reviewer.id,
    )
    assert merchant.status == MerchantStatus.VERIFIED.value
    assert merchant.custom_fee_rate == Decimal("0.0190")
    assert decision_review.reviewer_id == reviewer.id


def test_merchant_ownership_and_rejection_requires_notes(db_session: Session) -> None:
    """Unauthorized users cannot submit KYC and rejections must carry notes."""
    owner = _seed_user(db_session, "owner_a")
    stranger = _seed_user(db_session, "stranger_b")
    svc = MerchantService(db_session)

    merchant = svc.register_merchant(
        owner.id,
        MerchantRegisterRequest(
            business_name="Alpha Tech",
            legal_name="Alpha Tech Inc",
            registration_number="REG-778899",
            business_category="software",
            support_email="alpha@example.com",
        ),
    )

    with pytest.raises(AuthorizationError):
        svc.submit_for_verification(
            merchant.id,
            MerchantVerificationSubmitRequest(),
            actor_id=stranger.id,
            actor_roles=frozenset({UserRole.CUSTOMER.value}),
        )

    svc.submit_for_verification(
        merchant.id,
        MerchantVerificationSubmitRequest(),
        actor_id=owner.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )

    with pytest.raises(ValidationError):
        svc.review_verification(
            merchant.id,
            MerchantVerificationDecisionRequest(decision="reject"),
            reviewer_id=stranger.id,
        )
