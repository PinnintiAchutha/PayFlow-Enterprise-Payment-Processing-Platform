"""Pydantic schemas for user profiles, customers, merchants, KYC reviews, and API clients."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import EmailStr, Field

from app.core.constants import Currency, MerchantStatus
from app.schemas.common import PayFlowBaseSchema


class UserProfileUpdateRequest(PayFlowBaseSchema):
    """Self-service user profile update payload."""

    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=32)


class AdminUserStatusUpdateRequest(PayFlowBaseSchema):
    """Administrative user activation toggle."""

    is_active: bool


class CustomerProfileUpdateRequest(PayFlowBaseSchema):
    """Customer profile and billing preferences update."""

    country_code: str | None = Field(
        default=None, min_length=2, max_length=2, pattern=r"^[A-Z]{2}$"
    )
    default_currency: Currency | None = None
    billing_address_line1: str | None = Field(default=None, max_length=255)
    billing_city: str | None = Field(default=None, max_length=100)
    billing_postal_code: str | None = Field(default=None, max_length=24)


class CustomerProfileResponse(PayFlowBaseSchema):
    """Customer profile view."""

    id: str
    user_id: str
    customer_code: str
    kyc_tier: str
    country_code: str
    default_currency: str
    daily_spend_limit: Decimal
    billing_address_line1: str | None = None
    billing_city: str | None = None
    billing_postal_code: str | None = None
    risk_tier: str
    created_at: datetime


class MerchantRegisterRequest(PayFlowBaseSchema):
    """Merchant onboarding registration payload."""

    business_name: str = Field(..., min_length=2, max_length=180)
    legal_name: str = Field(..., min_length=2, max_length=200)
    registration_number: str = Field(..., min_length=3, max_length=80)
    business_category: str = Field(..., min_length=2, max_length=80)
    website_url: str | None = Field(default=None, max_length=255)
    support_email: EmailStr
    country_code: str = Field(default="US", min_length=2, max_length=2, pattern=r"^[A-Z]{2}$")
    settlement_currency: Currency = Currency.USD
    settlement_schedule: Literal["daily", "weekly", "manual"] = "daily"
    simulated_payout_account: str | None = Field(default=None, max_length=80)


class MerchantUpdateRequest(PayFlowBaseSchema):
    """Merchant profile update payload."""

    business_name: str | None = Field(default=None, min_length=2, max_length=180)
    website_url: str | None = Field(default=None, max_length=255)
    support_email: EmailStr | None = None
    settlement_schedule: Literal["daily", "weekly", "manual"] | None = None
    simulated_payout_account: str | None = Field(default=None, max_length=80)


class MerchantVerificationSubmitRequest(PayFlowBaseSchema):
    """Merchant submission for compliance verification."""

    notes: str | None = Field(default=None, max_length=1000)
    documents_confirmed: bool = True
    tax_id_confirmed: bool = True


class MerchantVerificationDecisionRequest(PayFlowBaseSchema):
    """Compliance officer review decision on a merchant verification submission."""

    decision: Literal["approve", "reject", "suspend", "request_info"]
    notes: str | None = Field(default=None, max_length=1000)
    custom_fee_rate: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("0.20"))
    custom_fixed_fee: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("10.00"))


class MerchantResponse(PayFlowBaseSchema):
    """Merchant summary and configuration view."""

    id: str
    owner_user_id: str
    merchant_code: str
    business_name: str
    legal_name: str
    registration_number: str
    business_category: str
    website_url: str | None = None
    support_email: EmailStr
    country_code: str
    settlement_currency: str
    status: MerchantStatus | str
    custom_fee_rate: Decimal | None = None
    custom_fixed_fee: Decimal | None = None
    settlement_schedule: str
    simulated_payout_account_masked: str | None = None
    verified_at: datetime | None = None
    rejection_reason: str | None = None
    created_at: datetime


class MerchantVerificationReviewResponse(PayFlowBaseSchema):
    """Merchant KYC review audit entry."""

    id: str
    merchant_id: str
    submitted_by: str
    reviewer_id: str | None = None
    decision: str
    notes: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime


class APIClientCreateRequest(PayFlowBaseSchema):
    """Request to issue a new simulated API client key."""

    client_name: str = Field(..., min_length=2, max_length=120)
    merchant_id: str | None = None
    scopes: list[str] = Field(default_factory=lambda: ["payments:read", "payments:initiate"])
    rate_limit_per_minute: int = Field(default=120, ge=10, le=5000)
    expires_in_days: int | None = Field(default=365, ge=1, le=1095)


class APIClientResponse(PayFlowBaseSchema):
    """Public metadata for an API client (never exposes key hash)."""

    id: str
    merchant_id: str | None = None
    owner_user_id: str
    client_name: str
    key_prefix: str
    scopes: list[str]
    rate_limit_per_minute: int
    is_active: bool
    last_used_at: datetime | None = None
    expires_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class APIClientCreatedResponse(APIClientResponse):
    """Returned once upon creation or rotation with the raw simulated API key."""

    raw_api_key: str


class BeneficialOwnerScreenItem(PayFlowBaseSchema):
    """Beneficial owner declaration for simulated KYC/AML screening."""

    full_name: str = Field(..., min_length=2, max_length=150)
    ownership_percent: Decimal = Field(..., gt=Decimal("0"), le=Decimal("100"))
    country_code: str = Field(..., min_length=2, max_length=2, pattern=r"^[A-Z]{2}$")
    is_pep: bool = False


class MerchantComplianceScreenRequest(PayFlowBaseSchema):
    """Request to run simulated AML watchlist and UBO screening on a merchant."""

    legal_name: str = Field(..., min_length=2, max_length=200)
    country_code: str = Field(..., min_length=2, max_length=2, pattern=r"^[A-Z]{2}$")
    beneficial_owners: list[BeneficialOwnerScreenItem] = Field(default_factory=list)


class WatchlistMatchResponse(PayFlowBaseSchema):
    """Individual watchlist match detail."""

    matched_entry: str
    list_name: str
    similarity_score: float
    subject_name: str


class MerchantComplianceScreenResponse(PayFlowBaseSchema):
    """Automated simulated KYC/AML screening outcome."""

    decision: str
    risk_points: int
    matches: list[WatchlistMatchResponse]
    findings: list[str]
