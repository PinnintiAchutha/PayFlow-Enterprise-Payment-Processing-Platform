"""Automated merchant risk underwriting, MCC risk tiering & rolling reserve policy."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount


class UnderwritingDecision(StrEnum):
    """Underwriting approval outcome for merchant onboarding and periodic review."""

    AUTO_APPROVED = "auto_approved"
    APPROVED_WITH_RESERVE = "approved_with_reserve"
    MANUAL_UNDERWRITING_REQUIRED = "manual_underwriting_required"
    DECLINED_PROHIBITED_MCC = "declined_prohibited_mcc"


MCC_BASE_RISK_POINTS: dict[str, int] = {
    "5411": 10,  # Grocery stores (low)
    "5734": 18,  # Computer software stores
    "5815": 25,  # Digital goods / media
    "4722": 48,  # Travel agencies / tour operators (delayed fulfillment)
    "5967": 95,  # High-risk / prohibited telemarketing / adult
    "7995": 92,  # Unlicensed gambling (prohibited in standard gateway)
}


@dataclass(frozen=True, slots=True)
class MerchantUnderwritingInput:
    """Risk inputs collected during merchant KYC/KYB underwriting review."""

    merchant_id: str
    mcc_code: str
    country_code: str
    months_in_operation: int
    projected_monthly_volume: Decimal
    average_ticket_amount: Decimal
    prior_chargeback_bps: Decimal = Decimal("0.00")
    kyc_documents_verified: bool = True
    beneficial_owner_verified: bool = True
    currency: Currency = Currency.USD


@dataclass(frozen=True, slots=True)
class UnderwritingPolicyResult:
    """Calculated risk score, payout cadence, rolling reserve %, and single-ticket cap."""

    assessment_reference: str
    merchant_id: str
    risk_score: int
    risk_band: str
    decision: UnderwritingDecision
    recommended_settlement_delay_days: int
    recommended_reserve_percent: Decimal
    recommended_single_ticket_cap: Decimal
    currency: Currency
    rationale: list[str] = field(default_factory=list)
    assessed_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class MerchantUnderwritingEngine:
    """Deterministic score-based merchant underwriting & reserve sizing policy engine."""

    HIGH_RISK_COUNTRIES = frozenset({"KP", "IR", "SY", "CU"})
    PROHIBITED_MCCS = frozenset({"5967", "7995"})

    @classmethod
    def evaluate(cls, profile: MerchantUnderwritingInput) -> UnderwritingPolicyResult:
        """Score merchant profile returning settlement schedule & reserve requirements."""
        if profile.months_in_operation < 0:
            raise ValidationError("months_in_operation cannot be negative.")
        if profile.projected_monthly_volume < Decimal("0"):
            raise ValidationError("projected_monthly_volume cannot be negative.")
        if profile.average_ticket_amount <= Decimal("0"):
            raise ValidationError("average_ticket_amount must be strictly positive.")

        mcc = profile.mcc_code.strip()
        country = profile.country_code.strip().upper()
        rationale: list[str] = []

        if country in cls.HIGH_RISK_COUNTRIES or mcc in cls.PROHIBITED_MCCS:
            rationale.append("Prohibited jurisdiction or prohibited MCC category.")
            return UnderwritingPolicyResult(
                assessment_reference=generate_reference("uw"),
                merchant_id=profile.merchant_id,
                risk_score=100,
                risk_band="prohibited",
                decision=UnderwritingDecision.DECLINED_PROHIBITED_MCC,
                recommended_settlement_delay_days=0,
                recommended_reserve_percent=Decimal("100.00"),
                recommended_single_ticket_cap=quantize_amount(Decimal("0"), profile.currency),
                currency=profile.currency,
                rationale=rationale,
            )

        score = MCC_BASE_RISK_POINTS.get(mcc, 30)
        rationale.append(f"Base MCC {mcc} risk weight: {score} pts.")

        if profile.months_in_operation < 6:
            score += 20
            rationale.append("Startup merchant (< 6 months history): +20 pts.")
        elif profile.months_in_operation >= 36:
            score = max(5, score - 8)

        if not profile.kyc_documents_verified or not profile.beneficial_owner_verified:
            score += 25
            rationale.append("Incomplete KYB/beneficial ownership verification: +25 pts.")

        if profile.prior_chargeback_bps >= Decimal("90.00"):
            score += 30
            rationale.append("Elevated historical chargeback rate (>= 90 bps): +30 pts.")
        elif profile.prior_chargeback_bps >= Decimal("50.00"):
            score += 12
            rationale.append("Moderate historical chargeback rate (>= 50 bps): +12 pts.")

        if profile.average_ticket_amount >= Decimal("2500.00"):
            score += 10
            rationale.append("High average ticket size (>= 2500): +10 pts.")

        score = min(100, max(0, score))

        if score <= 30:
            band = "low"
            decision = UnderwritingDecision.AUTO_APPROVED
            delay_days = 1
            reserve_pct = Decimal("0.00")
            cap = quantize_amount(profile.average_ticket_amount * Decimal("10"), profile.currency)
        elif score <= 55:
            band = "medium"
            decision = UnderwritingDecision.APPROVED_WITH_RESERVE
            delay_days = 3
            reserve_pct = Decimal("5.00")
            cap = quantize_amount(profile.average_ticket_amount * Decimal("5"), profile.currency)
        elif score <= 75:
            band = "elevated"
            decision = UnderwritingDecision.APPROVED_WITH_RESERVE
            delay_days = 7
            reserve_pct = Decimal("10.00")
            cap = quantize_amount(profile.average_ticket_amount * Decimal("3"), profile.currency)
        else:
            band = "high"
            decision = UnderwritingDecision.MANUAL_UNDERWRITING_REQUIRED
            delay_days = 14
            reserve_pct = Decimal("15.00")
            cap = quantize_amount(profile.average_ticket_amount * Decimal("2"), profile.currency)

        return UnderwritingPolicyResult(
            assessment_reference=generate_reference("uw"),
            merchant_id=profile.merchant_id,
            risk_score=score,
            risk_band=band,
            decision=decision,
            recommended_settlement_delay_days=delay_days,
            recommended_reserve_percent=reserve_pct,
            recommended_single_ticket_cap=cap,
            currency=profile.currency,
            rationale=rationale,
        )
