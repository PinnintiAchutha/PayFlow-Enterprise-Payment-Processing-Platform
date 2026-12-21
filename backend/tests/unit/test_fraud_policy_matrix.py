"""Unit tests for DynamicRiskPolicyEngine overrides, blocklists, and allowlists."""

from decimal import Decimal

from app.core.constants import RiskLevel
from app.fraud.policy_matrix import DynamicRiskPolicyEngine, MerchantRiskProfile
from app.fraud.rules import RiskContext


def test_merchant_risk_profile_allowlist_country_block_and_tuning() -> None:
    policy_engine = DynamicRiskPolicyEngine()
    policy_engine.register_profile(
        MerchantRiskProfile(
            merchant_id="mrc_vip",
            review_threshold=45,
            auto_block_threshold=80,
            high_amount_threshold=Decimal("5000.00"),
            blocked_countries=frozenset({"ZZ"}),
            allowlisted_customer_ids=frozenset({"cust_trusted"}),
            rule_weight_multipliers={"HIGH_AMOUNT_THRESHOLD": Decimal("0.5")},
        )
    )

    high_ctx = RiskContext(
        amount=Decimal("6000.00"),
        currency="USD",
        merchant_category="retail",
        merchant_country="US",
        customer_country="US",
    )
    # Allowlisted customer bypasses risk triggers cleanly
    allowed = policy_engine.evaluate_with_policy(
        merchant_id="mrc_vip",
        customer_user_id="cust_trusted",
        ctx=high_ctx,
    )
    assert allowed.evaluation.score == 0
    assert allowed.evaluation.recommended_action == "allow"

    # Blocked country immediately blocks 100 CRITICAL
    blocked_ctx = RiskContext(
        amount=Decimal("50.00"),
        currency="USD",
        merchant_category="retail",
        merchant_country="US",
        customer_country="ZZ",
    )
    blocked = policy_engine.evaluate_with_policy(
        merchant_id="mrc_vip",
        customer_user_id="cust_new",
        ctx=blocked_ctx,
    )
    assert blocked.evaluation.score == 100
    assert blocked.evaluation.risk_level == RiskLevel.CRITICAL
    assert blocked.evaluation.recommended_action == "block"

    # Weight multiplier halves HIGH_AMOUNT_THRESHOLD (30 -> 15) + XX tier (+35) = 50 -> REVIEW
    tuned_ctx = RiskContext(
        amount=Decimal("6000.00"),
        currency="USD",
        merchant_category="retail",
        merchant_country="US",
        customer_country="XX",
    )
    tuned = policy_engine.evaluate_with_policy(
        merchant_id="mrc_vip",
        customer_user_id="cust_regular",
        ctx=tuned_ctx,
    )
    assert tuned.evaluation.recommended_action == "review"
    assert len(tuned.policy_overrides_applied) >= 2
