"""Per-merchant fraud risk policy tuning, country tiers, allowlists, and explainability."""

from dataclasses import dataclass, field
from decimal import Decimal

from app.core.constants import RiskLevel
from app.fraud.rules import FraudRuleEngine, RiskContext, RiskEvaluation, RuleTrigger

SIMULATED_COUNTRY_RISK_ADDON: dict[str, int] = {
    "US": 0,
    "CA": 0,
    "GB": 0,
    "DE": 0,
    "FR": 0,
    "SG": 0,
    "AU": 0,
    "IN": 5,
    "BR": 10,
    "XX": 35,
}


@dataclass(frozen=True, slots=True)
class MerchantRiskProfile:
    """Configurable per-merchant fraud policy overrides."""

    merchant_id: str
    review_threshold: int = 55
    auto_block_threshold: int = 85
    high_amount_threshold: Decimal = Decimal("10000.00")
    velocity_max_count: int = 5
    blocked_countries: frozenset[str] = field(default_factory=frozenset)
    allowlisted_customer_ids: frozenset[str] = field(default_factory=frozenset)
    rule_weight_multipliers: dict[str, Decimal] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ExplainedRiskDecision:
    """Human-readable analyst summary wrapping adjusted RiskEvaluation."""

    evaluation: RiskEvaluation
    policy_overrides_applied: list[str]
    analyst_summary: str


class DynamicRiskPolicyEngine:
    """Applies merchant-specific risk policies and country tiers atop FraudRuleEngine."""

    def __init__(self, base_engine: FraudRuleEngine | None = None) -> None:
        self.base_engine = base_engine or FraudRuleEngine()
        self._profiles: dict[str, MerchantRiskProfile] = {}

    def register_profile(self, profile: MerchantRiskProfile) -> None:
        """Store or update merchant fraud policy overrides."""
        self._profiles[profile.merchant_id] = profile

    def get_profile(self, merchant_id: str) -> MerchantRiskProfile:
        """Return merchant-specific profile or safe platform default."""
        return self._profiles.get(merchant_id, MerchantRiskProfile(merchant_id=merchant_id))

    def evaluate_with_policy(
        self,
        *,
        merchant_id: str,
        customer_user_id: str,
        ctx: RiskContext,
    ) -> ExplainedRiskDecision:
        """Evaluate transaction context with merchant overrides, allowlists, and country blocks."""
        profile = self.get_profile(merchant_id)
        notes: list[str] = []

        if customer_user_id in profile.allowlisted_customer_ids:
            notes.append("Customer allowlisted by merchant risk profile.")
            return ExplainedRiskDecision(
                evaluation=RiskEvaluation(
                    score=0,
                    risk_level=RiskLevel.LOW,
                    recommended_action="allow",
                    triggered_rules=(),
                ),
                policy_overrides_applied=notes,
                analyst_summary="Allowed cleanly via verified merchant customer allowlist.",
            )

        cust_country = (ctx.customer_country or "").upper()
        if cust_country and cust_country in profile.blocked_countries:
            trigger = RuleTrigger(
                rule_code="MERCHANT_COUNTRY_BLOCKLIST",
                weight=100,
                severity="critical",
                reason=f"Customer country '{cust_country}' is blocked by merchant policy.",
            )
            notes.append(f"Blocked country rule matched for {cust_country}.")
            return ExplainedRiskDecision(
                evaluation=RiskEvaluation(
                    score=100,
                    risk_level=RiskLevel.CRITICAL,
                    recommended_action="block",
                    triggered_rules=(trigger,),
                ),
                policy_overrides_applied=notes,
                analyst_summary=trigger.reason,
            )

        tuned_ctx = RiskContext(
            amount=ctx.amount,
            currency=ctx.currency,
            merchant_category=ctx.merchant_category,
            merchant_country=ctx.merchant_country,
            customer_country=ctx.customer_country,
            customer_account_age_hours=ctx.customer_account_age_hours,
            recent_tx_count_window=ctx.recent_tx_count_window,
            recent_failed_count_window=ctx.recent_failed_count_window,
            recent_refund_count_30d=ctx.recent_refund_count_30d,
            high_amount_threshold=profile.high_amount_threshold,
            velocity_max_count=profile.velocity_max_count,
            occurred_at=ctx.occurred_at,
            payment_method=ctx.payment_method,
        )
        base_eval = self.base_engine.evaluate(tuned_ctx)

        adjusted_triggers: list[RuleTrigger] = []
        raw_score = 0
        for trig in base_eval.triggered_rules:
            mult = profile.rule_weight_multipliers.get(trig.rule_code, Decimal("1.0"))
            new_weight = max(0, int((Decimal(trig.weight) * mult).to_integral_value()))
            if new_weight != trig.weight:
                notes.append(f"Adjusted {trig.rule_code} weight {trig.weight} -> {new_weight}")
            raw_score += new_weight
            adjusted_triggers.append(
                RuleTrigger(
                    rule_code=trig.rule_code,
                    weight=new_weight,
                    severity=trig.severity,
                    reason=trig.reason,
                )
            )

        addon = SIMULATED_COUNTRY_RISK_ADDON.get(cust_country, 15 if cust_country else 0)
        if addon > 0:
            raw_score += addon
            notes.append(f"Added country tier risk +{addon} for {cust_country}")
            adjusted_triggers.append(
                RuleTrigger(
                    rule_code="COUNTRY_TIER_ADJUSTMENT",
                    weight=addon,
                    severity="medium" if addon < 25 else "high",
                    reason=f"Elevated regional risk tier for country '{cust_country}'.",
                )
            )

        final_score = min(100, raw_score)
        if final_score >= profile.auto_block_threshold:
            level = RiskLevel.CRITICAL
            action = "block"
        elif final_score >= profile.review_threshold:
            level = RiskLevel.HIGH
            action = "review"
        elif final_score >= 25:
            level = RiskLevel.MEDIUM
            action = "allow"
        else:
            level = RiskLevel.LOW
            action = "allow"

        evaluation = RiskEvaluation(
            score=final_score,
            risk_level=level,
            recommended_action=action,
            triggered_rules=tuple(adjusted_triggers),
        )
        summary = (
            f"Score {final_score}/100 ({level.value}) -> {action.upper()}. "
            f"Matched {len(adjusted_triggers)} rule(s)."
        )
        return ExplainedRiskDecision(
            evaluation=evaluation,
            policy_overrides_applied=notes,
            analyst_summary=summary,
        )
