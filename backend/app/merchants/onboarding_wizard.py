"""Structured multi-step merchant KYB onboarding wizard, MCC risk matrix, and fee presets."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount


class OnboardingStep(StrEnum):
    """Sequential KYB onboarding checkpoints completed prior to merchant activation."""

    BUSINESS_PROFILE = "business_profile"
    UBO_DISCLOSURE = "ubo_disclosure"
    PAYOUT_BANK_SIMULATION = "payout_bank_simulation"
    PRICING_ACCEPTANCE = "pricing_acceptance"
    READY_FOR_COMPLIANCE = "ready_for_compliance"


class MCCRiskTier(StrEnum):
    """Underwriting risk tier assigned from Merchant Category Code classification."""

    STANDARD = "standard"
    ELEVATED = "elevated"
    PROHIBITED = "prohibited"


@dataclass(frozen=True, slots=True)
class FeeSchedulePreset:
    """Negotiated or standard processing fee schedule quoted during merchant onboarding."""

    preset_code: str
    percentage_rate: Decimal
    fixed_fee: Decimal
    rolling_reserve_rate: Decimal
    settlement_delay_days: int
    currency: Currency


@dataclass
class OnboardingApplication:
    """Stateful multi-step KYB application tracked until compliance approval."""

    application_reference: str
    owner_user_id: str
    business_name: str
    mcc_code: str
    risk_tier: MCCRiskTier
    country_code: str
    settlement_currency: Currency
    completed_steps: set[OnboardingStep] = field(default_factory=set)
    ubo_names: list[str] = field(default_factory=list)
    total_ubo_ownership: Decimal = Decimal("0.00")
    simulated_iban_last4: str | None = None
    fee_preset: FeeSchedulePreset | None = None
    submitted_to_kyc: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def completion_percent(self) -> int:
        """Compute completion percentage out of the four core onboarding checkpoints."""
        core_steps = {
            OnboardingStep.BUSINESS_PROFILE,
            OnboardingStep.UBO_DISCLOSURE,
            OnboardingStep.PAYOUT_BANK_SIMULATION,
            OnboardingStep.PRICING_ACCEPTANCE,
        }
        done = len(core_steps & self.completed_steps)
        return int((done / len(core_steps)) * 100)


class MerchantOnboardingWizard:
    """Guides merchant applicants through MCC underwriting, UBO validation, and pricing."""

    MCC_RISK_MATRIX: dict[str, tuple[str, MCCRiskTier]] = {
        "5734": ("Computer Software Stores (SaaS)", MCCRiskTier.STANDARD),
        "5999": ("General E-Commerce Retail", MCCRiskTier.STANDARD),
        "5812": ("Restaurants & Hospitality", MCCRiskTier.STANDARD),
        "4722": ("Travel Agencies & Ticketing", MCCRiskTier.ELEVATED),
        "6051": ("Quasi-Cash / Digital Assets", MCCRiskTier.ELEVATED),
        "7995": ("Unlicensed Gambling / Betting", MCCRiskTier.PROHIBITED),
    }

    def __init__(self) -> None:
        self._apps: dict[str, OnboardingApplication] = {}

    @classmethod
    def classify_mcc(cls, mcc_code: str) -> tuple[str, MCCRiskTier]:
        """Validate 4-digit MCC code returning category description and underwriting tier."""
        cleaned = mcc_code.strip()
        if not (cleaned.isdigit() and len(cleaned) == 4):
            raise ValidationError("MCC code must be a 4-digit numeric string.")
        if cleaned in cls.MCC_RISK_MATRIX:
            return cls.MCC_RISK_MATRIX[cleaned]
        return ("General Commercial Services", MCCRiskTier.STANDARD)

    def start_application(
        self,
        *,
        owner_user_id: str,
        business_name: str,
        mcc_code: str,
        country_code: str,
        settlement_currency: Currency = Currency.USD,
        now: datetime | None = None,
    ) -> OnboardingApplication:
        """Open a KYB onboarding session blocking prohibited MCC classifications."""
        if len(business_name.strip()) < 2:
            raise ValidationError("Business name must be at least 2 characters.")
        _, tier = self.classify_mcc(mcc_code)
        if tier == MCCRiskTier.PROHIBITED:
            raise ValidationError(
                f"MCC '{mcc_code}' is classified as PROHIBITED under PayFlow policy."
            )

        ts = now or datetime.now(UTC)
        app = OnboardingApplication(
            application_reference=generate_reference("onb"),
            owner_user_id=owner_user_id,
            business_name=business_name.strip(),
            mcc_code=mcc_code.strip(),
            risk_tier=tier,
            country_code=country_code.strip().upper(),
            settlement_currency=settlement_currency,
            completed_steps={OnboardingStep.BUSINESS_PROFILE},
            created_at=ts,
            updated_at=ts,
        )
        self._apps[app.application_reference] = app
        return app

    def get_application(self, application_reference: str) -> OnboardingApplication:
        """Fetch onboarding application or raise NotFoundError."""
        app = self._apps.get(application_reference)
        if app is None:
            raise NotFoundError(
                "OnboardingApplication not found.",
                details={"application_reference": application_reference},
            )
        return app

    def record_ubo_disclosure(
        self,
        application_reference: str,
        *,
        owners: list[tuple[str, Decimal]],
        now: datetime | None = None,
    ) -> OnboardingApplication:
        """Validate UBO ownership percentages (sum <= 100%, >=25% declared) cleanly."""
        app = self.get_application(application_reference)
        if app.submitted_to_kyc:
            raise ConflictError("Cannot edit UBO disclosure after submission.")
        if not owners:
            raise ValidationError("At least one beneficial owner or control person is required.")

        total = Decimal("0.00")
        names: list[str] = []
        for full_name, pct in owners:
            if len(full_name.strip()) < 2:
                raise ValidationError("Beneficial owner name cannot be blank.")
            if pct <= Decimal("0") or pct > Decimal("100"):
                raise ValidationError(f"Invalid ownership percentage for '{full_name}'.")
            total += pct
            names.append(full_name.strip())

        if total > Decimal("100.00"):
            raise ValidationError("Aggregate UBO ownership cannot exceed 100.00%.")
        if total < Decimal("25.00"):
            raise ValidationError(
                "Declared beneficial ownership must total at least 25.00% for KYB."
            )

        app.ubo_names = names
        app.total_ubo_ownership = total
        app.completed_steps.add(OnboardingStep.UBO_DISCLOSURE)
        app.updated_at = now or datetime.now(UTC)
        return app

    def link_simulated_payout_bank(
        self,
        application_reference: str,
        *,
        simulated_iban_or_routing: str,
        now: datetime | None = None,
    ) -> OnboardingApplication:
        """Link non-sensitive simulated payout bank reference keeping only trailing 4 chars."""
        app = self.get_application(application_reference)
        if app.submitted_to_kyc:
            raise ConflictError("Cannot modify payout configuration after submission.")
        cleaned = simulated_iban_or_routing.strip()
        if len(cleaned) < 8:
            raise ValidationError("Simulated payout account reference must be at least 8 chars.")

        app.simulated_iban_last4 = cleaned[-4:]
        app.completed_steps.add(OnboardingStep.PAYOUT_BANK_SIMULATION)
        app.updated_at = now or datetime.now(UTC)
        return app

    def quote_and_accept_pricing(
        self,
        application_reference: str,
        *,
        projected_monthly_volume: Decimal,
        now: datetime | None = None,
    ) -> OnboardingApplication:
        """Assign tiered pricing & rolling reserve preset based on volume & MCC risk."""
        app = self.get_application(application_reference)
        if app.submitted_to_kyc:
            raise ConflictError("Cannot alter accepted pricing after submission.")
        if projected_monthly_volume <= Decimal("0"):
            raise ValidationError("Projected monthly volume must be positive.")

        if projected_monthly_volume >= Decimal("250000.00"):
            code = "ENTERPRISE_PLUS"
            pct_rate = Decimal("0.0195")
            fixed = quantize_amount(Decimal("0.20"), app.settlement_currency)
        else:
            code = "STANDARD_GROWTH"
            pct_rate = Decimal("0.0275")
            fixed = quantize_amount(Decimal("0.30"), app.settlement_currency)

        reserve = Decimal("0.10") if app.risk_tier == MCCRiskTier.ELEVATED else Decimal("0.00")
        delay = 7 if app.risk_tier == MCCRiskTier.ELEVATED else 2

        app.fee_preset = FeeSchedulePreset(
            preset_code=code,
            percentage_rate=pct_rate,
            fixed_fee=fixed,
            rolling_reserve_rate=reserve,
            settlement_delay_days=delay,
            currency=app.settlement_currency,
        )
        app.completed_steps.add(OnboardingStep.PRICING_ACCEPTANCE)
        app.updated_at = now or datetime.now(UTC)
        return app

    def submit_for_compliance(
        self,
        application_reference: str,
        *,
        now: datetime | None = None,
    ) -> OnboardingApplication:
        """Submit onboarding packet once all four required checkpoints are 100% complete."""
        app = self.get_application(application_reference)
        if app.submitted_to_kyc:
            raise ConflictError("Application has already been submitted.")
        if app.completion_percent < 100:
            raise ValidationError(
                "All onboarding steps must be completed before compliance submission.",
                details={"completion_percent": app.completion_percent},
            )
        app.submitted_to_kyc = True
        app.completed_steps.add(OnboardingStep.READY_FOR_COMPLIANCE)
        app.updated_at = now or datetime.now(UTC)
        return app
