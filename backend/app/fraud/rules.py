"""Deterministic rule-based fraud scoring and anomaly detection engine."""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol

from app.core.constants import RiskLevel


@dataclass(frozen=True, slots=True)
class RiskContext:
    """Contextual signals evaluated for a payment or financial event."""

    amount: Decimal
    currency: str
    merchant_category: str
    merchant_country: str
    customer_country: str | None = None
    customer_account_age_hours: float = 720.0
    recent_tx_count_window: int = 0
    recent_failed_count_window: int = 0
    recent_refund_count_30d: int = 0
    high_amount_threshold: Decimal = Decimal("10000.00")
    velocity_max_count: int = 5
    occurred_at: datetime | None = None
    payment_method: str = "simulated_card"


@dataclass(frozen=True, slots=True)
class RuleTrigger:
    """Audit record of an individual fraud rule match."""

    rule_code: str
    weight: int
    severity: str
    reason: str


@dataclass(frozen=True, slots=True)
class RiskEvaluation:
    """Composite fraud risk score and action recommendation."""

    score: int
    risk_level: RiskLevel
    recommended_action: str  # allow, review, block
    triggered_rules: tuple[RuleTrigger, ...] = field(default_factory=tuple)


class FraudRule(Protocol):
    """Protocol implemented by all pluggable PayFlow risk rules."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        """Return RuleTrigger if rule matches, else None."""


class HighAmountRule:
    """Flags single transactions meeting or exceeding configured high-value threshold."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.amount >= ctx.high_amount_threshold * Decimal("2"):
            return RuleTrigger(
                rule_code="EXTREME_HIGH_AMOUNT",
                weight=45,
                severity="critical",
                reason=f"Amount {ctx.amount} exceeds 2x high-value threshold.",
            )
        if ctx.amount >= ctx.high_amount_threshold:
            return RuleTrigger(
                rule_code="HIGH_AMOUNT_THRESHOLD",
                weight=30,
                severity="high",
                reason=f"Amount {ctx.amount} meets high-value threshold.",
            )
        return None


class VelocitySpikeRule:
    """Flags abnormal short-window transaction bursts."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.recent_tx_count_window >= ctx.velocity_max_count * 2:
            return RuleTrigger(
                rule_code="SEVERE_VELOCITY_BURST",
                weight=45,
                severity="critical",
                reason=f"{ctx.recent_tx_count_window} transactions in short velocity window.",
            )
        if ctx.recent_tx_count_window >= ctx.velocity_max_count:
            return RuleTrigger(
                rule_code="VELOCITY_LIMIT_EXCEEDED",
                weight=25,
                severity="medium",
                reason=f"Velocity count {ctx.recent_tx_count_window} reached threshold.",
            )
        return None


class RepeatedFailureBurstRule:
    """Detects credential/card-testing patterns via repeated recent declines."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.recent_failed_count_window >= 3:
            return RuleTrigger(
                rule_code="REPEATED_DECLINE_TESTING",
                weight=35,
                severity="high",
                reason=f"{ctx.recent_failed_count_window} failed attempts detected recently.",
            )
        return None


class GeoCountryMismatchRule:
    """Flags cross-border discrepancy between customer profile and merchant country."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if (
            ctx.customer_country
            and ctx.merchant_country
            and ctx.customer_country.upper() != ctx.merchant_country.upper()
            and ctx.amount >= Decimal("500.00")
        ):
            return RuleTrigger(
                rule_code="CROSS_BORDER_MISMATCH",
                weight=15,
                severity="medium",
                reason=(
                    f"Customer country ({ctx.customer_country}) differs from "
                    f"merchant country ({ctx.merchant_country})."
                ),
            )
        return None


class NewAccountHighValueRule:
    """Flags high-value activity from newly registered accounts (<24 hours old)."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.customer_account_age_hours < 24.0 and ctx.amount >= Decimal("1000.00"):
            return RuleTrigger(
                rule_code="NEW_ACCOUNT_HIGH_VALUE",
                weight=25,
                severity="high",
                reason="High-value payment from account under 24 hours old.",
            )
        return None


class HighRiskMerchantCategoryRule:
    """Adds baseline risk weight for elevated-chargeback merchant verticals."""

    HIGH_RISK_CATEGORIES = frozenset({"crypto_sim", "gaming", "gift_cards", "luxury_goods"})

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.merchant_category.lower() in self.HIGH_RISK_CATEGORIES:
            return RuleTrigger(
                rule_code="HIGH_RISK_CATEGORY",
                weight=20,
                severity="medium",
                reason=f"Merchant category '{ctx.merchant_category}' carries elevated risk.",
            )
        return None


class RoundAmountStructuringRule:
    """Detects large exact-thousand round-number transactions often seen in structuring."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.amount >= Decimal("3000.00") and ctx.amount % Decimal("1000.00") == Decimal("0"):
            return RuleTrigger(
                rule_code="ROUND_AMOUNT_STRUCTURING",
                weight=10,
                severity="low",
                reason=f"Large exact-thousand amount ({ctx.amount}) flagged for structuring check.",
            )
        return None


class RefundAbuseHistoryRule:
    """Flags customers with excessive recent refund activity."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.recent_refund_count_30d >= 4:
            return RuleTrigger(
                rule_code="ELEVATED_REFUND_HISTORY",
                weight=20,
                severity="medium",
                reason=f"Customer has {ctx.recent_refund_count_30d} refunds in the past 30 days.",
            )
        return None


class OffHoursHighValueRule:
    """Flags large transactions occurring between 01:00 and 04:59 UTC."""

    def evaluate(self, ctx: RiskContext) -> RuleTrigger | None:
        if ctx.occurred_at is not None and 1 <= ctx.occurred_at.hour <= 4:
            if ctx.amount >= Decimal("2500.00"):
                return RuleTrigger(
                    rule_code="OFF_HOURS_HIGH_VALUE",
                    weight=10,
                    severity="low",
                    reason="High-value transaction initiated during off-peak UTC hours.",
                )
        return None


class FraudRuleEngine:
    """Evaluates RiskContext across registered fraud rules and computes risk bucket."""

    DEFAULT_RULES: tuple[FraudRule, ...] = (
        HighAmountRule(),
        VelocitySpikeRule(),
        RepeatedFailureBurstRule(),
        GeoCountryMismatchRule(),
        NewAccountHighValueRule(),
        HighRiskMerchantCategoryRule(),
        RoundAmountStructuringRule(),
        RefundAbuseHistoryRule(),
        OffHoursHighValueRule(),
    )

    def __init__(
        self,
        *,
        rules: tuple[FraudRule, ...] | None = None,
        review_threshold: int = 55,
        auto_block_threshold: int = 85,
    ) -> None:
        self.rules = rules or self.DEFAULT_RULES
        self.review_threshold = review_threshold
        self.auto_block_threshold = auto_block_threshold

    def evaluate(self, ctx: RiskContext) -> RiskEvaluation:
        """Score context from 0..100 and map to RiskLevel and action."""
        triggers: list[RuleTrigger] = []
        raw_score = 0
        for rule in self.rules:
            match = rule.evaluate(ctx)
            if match is not None:
                triggers.append(match)
                raw_score += match.weight

        score = min(100, raw_score)
        if score >= self.auto_block_threshold:
            level = RiskLevel.CRITICAL
            action = "block"
        elif score >= self.review_threshold:
            level = RiskLevel.HIGH
            action = "review"
        elif score >= 25:
            level = RiskLevel.MEDIUM
            action = "allow"
        else:
            level = RiskLevel.LOW
            action = "allow"

        return RiskEvaluation(
            score=score,
            risk_level=level,
            recommended_action=action,
            triggered_rules=tuple(triggers),
        )
