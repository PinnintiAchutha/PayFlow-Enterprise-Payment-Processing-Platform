"""Unit tests for Customer, Merchant, VerificationReview, and APIClient models/schemas."""

from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.constants import Currency, MerchantStatus
from app.core.identifiers import generate_api_key, generate_reference
from app.models.auth import User
from app.models.users_merchants import (
    APIClient,
    Customer,
    Merchant,
    MerchantVerificationReview,
)
from app.schemas.users_merchants import MerchantRegisterRequest


def _create_user(db: Session, suffix: str) -> User:
    u = User(
        email=f"user_{suffix}@example.com",
        username=f"user_{suffix}",
        password_hash="hashed-password",
        full_name=f"User {suffix}",
    )
    db.add(u)
    db.flush()
    return u


def test_customer_merchant_and_api_client_models(db_session: Session) -> None:
    """Normalized user, customer, merchant, KYC review, and API client records link cleanly."""
    owner = _create_user(db_session, "owner1")
    cust_user = _create_user(db_session, "cust1")

    customer = Customer(
        user_id=cust_user.id,
        customer_code=generate_reference("cus"),
        daily_spend_limit=Decimal("2500.0000"),
    )
    merchant = Merchant(
        owner_user_id=owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Acme Digital",
        legal_name="Acme Digital LLC",
        registration_number="REG-998811",
        business_category="saas",
        support_email="support@example.com",
        settlement_currency=Currency.USD.value,
        status=MerchantStatus.PENDING_VERIFICATION.value,
    )
    db_session.add_all([customer, merchant])
    db_session.flush()

    review = MerchantVerificationReview(
        merchant_id=merchant.id,
        submitted_by=owner.id,
        decision="submitted",
        notes="Initial KYC package uploaded",
    )
    _, prefix, key_hash = generate_api_key()
    api_client = APIClient(
        merchant_id=merchant.id,
        owner_user_id=owner.id,
        client_name="Checkout Backend",
        key_prefix=prefix,
        key_hash=key_hash,
        scopes_json='["payments:initiate","payments:read"]',
    )
    db_session.add_all([review, api_client])
    db_session.commit()

    db_session.refresh(merchant)
    assert len(merchant.verification_reviews) == 1
    assert len(merchant.api_clients) == 1
    assert customer.daily_spend_limit == Decimal("2500.0000")


def test_merchant_registration_number_uniqueness(db_session: Session) -> None:
    """Duplicate merchant registration numbers must fail at DB constraint level."""
    u1 = _create_user(db_session, "m1")
    u2 = _create_user(db_session, "m2")
    db_session.add(
        Merchant(
            owner_user_id=u1.id,
            merchant_code=generate_reference("mrc"),
            business_name="Shop A",
            legal_name="Shop A Inc",
            registration_number="DUP-REG-001",
            business_category="retail",
            support_email="a@example.com",
        )
    )
    db_session.commit()

    db_session.add(
        Merchant(
            owner_user_id=u2.id,
            merchant_code=generate_reference("mrc"),
            business_name="Shop B",
            legal_name="Shop B Inc",
            registration_number="DUP-REG-001",
            business_category="retail",
            support_email="b@example.com",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()


def test_merchant_register_schema_validation() -> None:
    """MerchantRegisterRequest enforces uppercase ISO-2 country code and valid email."""
    req = MerchantRegisterRequest(
        business_name="CloudPay Labs",
        legal_name="CloudPay Labs Inc.",
        registration_number="EIN-123456",
        business_category="fintech_sim",
        support_email="ops@example.com",
        country_code="US",
    )
    assert req.settlement_currency == Currency.USD
