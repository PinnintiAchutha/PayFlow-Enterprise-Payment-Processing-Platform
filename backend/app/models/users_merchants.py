"""Normalized Customer, Merchant, Verification Review, and APIClient ORM models."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import Currency, MerchantStatus
from app.models.base import (
    Base,
    MoneyColumnType,
    SoftDeleteMixin,
    TimestampMixin,
    UUIDPrimaryKeyMixin,
)


class Customer(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """Customer profile and spending tier metadata linked to a User account."""

    __tablename__ = "customers"
    __table_args__ = (
        Index("ix_customers_country_kyc", "country_code", "kyc_tier"),
    )

    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    customer_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    kyc_tier: Mapped[str] = mapped_column(String(30), default="basic", nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    default_currency: Mapped[str] = mapped_column(
        String(3), default=Currency.USD.value, nullable=False
    )
    daily_spend_limit: Mapped[Decimal] = mapped_column(
        MoneyColumnType, default=Decimal("5000.0000"), nullable=False
    )
    billing_address_line1: Mapped[str | None] = mapped_column(String(255), nullable=True)
    billing_city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    billing_postal_code: Mapped[str | None] = mapped_column(String(24), nullable=True)
    risk_tier: Mapped[str] = mapped_column(String(20), default="standard", nullable=False)


class Merchant(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """Enterprise merchant business profile, verification state, and payout settings."""

    __tablename__ = "merchants"
    __table_args__ = (
        Index("ix_merchants_status_category", "status", "business_category"),
    )

    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    merchant_code: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    business_name: Mapped[str] = mapped_column(String(180), nullable=False, index=True)
    legal_name: Mapped[str] = mapped_column(String(200), nullable=False)
    registration_number: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    business_category: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    website_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    support_email: Mapped[str] = mapped_column(String(255), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), default="US", nullable=False)
    settlement_currency: Mapped[str] = mapped_column(
        String(3), default=Currency.USD.value, nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(32), default=MerchantStatus.PENDING_VERIFICATION.value, nullable=False, index=True
    )
    custom_fee_rate: Mapped[Decimal | None] = mapped_column(MoneyColumnType, nullable=True)
    custom_fixed_fee: Mapped[Decimal | None] = mapped_column(MoneyColumnType, nullable=True)
    settlement_schedule: Mapped[str] = mapped_column(String(20), default="daily", nullable=False)
    simulated_payout_account: Mapped[str | None] = mapped_column(String(80), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified_by: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    verification_reviews: Mapped[list["MerchantVerificationReview"]] = relationship(
        back_populates="merchant",
        cascade="all, delete-orphan",
    )
    api_clients: Mapped[list["APIClient"]] = relationship(
        back_populates="merchant",
        cascade="all, delete-orphan",
    )


class MerchantVerificationReview(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Audit trail of merchant KYC/verification submissions and compliance decisions."""

    __tablename__ = "merchant_verification_reviews"

    merchant_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    submitted_by: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    decision: Mapped[str] = mapped_column(String(32), default="submitted", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    checklist_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    merchant: Mapped["Merchant"] = relationship(back_populates="verification_reviews")


class APIClient(Base, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """Programmatic API client credentials (hashed) scoped to a merchant or platform user."""

    __tablename__ = "api_clients"
    __table_args__ = (
        Index("ix_api_clients_merchant_active", "merchant_id", "is_active"),
    )

    merchant_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("merchants.id", ondelete="CASCADE"), nullable=True, index=True
    )
    owner_user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_name: Mapped[str] = mapped_column(String(120), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    scopes_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    rate_limit_per_minute: Mapped[int] = mapped_column(Integer, default=120, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    merchant: Mapped["Merchant | None"] = relationship(back_populates="api_clients")
