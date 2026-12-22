"""Unit tests for FraudRuleEngine risk scoring and deterministic rule triggers."""

from datetime import UTC, datetime
from decimal import Decimal

from app.core.constants import RiskLevel
from app.fraud.rules import FraudRuleEngine, RiskContext


def test_low_risk_standard_payment() -> None:
    """Normal small domestic purchase scores LOW and is allowed."""
    engine = FraudRuleEngine()
    res = engine.evaluate(
        RiskContext(
            amount=Decimal("45.00"),
            currency="USD",
            merchant_category="ecommerce",
            merchant_country="US",
            customer_country="US",
            customer_account_age_hours=1000.0,
            recent_tx_count_window=1,
        )
    )
    assert res.score < 25
    assert res.risk_level == RiskLevel.LOW
    assert res.recommended_action == "allow"
    assert len(res.triggered_rules) == 0


def test_medium_review_and_critical_block_scoring() -> None:
    """Compound risk signals trigger review or automatic block thresholds."""
    engine = FraudRuleEngine(review_threshold=55, auto_block_threshold=85)

    # Review case: High amount (30) + cross-border (15) + round structuring (10) = 55
    review_res = engine.evaluate(
        RiskContext(
            amount=Decimal("10000.00"),
            currency="USD",
            merchant_category="ecommerce",
            merchant_country="GB",
            customer_country="US",
        )
    )
    assert review_res.score == 55
    assert review_res.risk_level == RiskLevel.HIGH
    assert review_res.recommended_action == "review"

    # Block case: Extreme amount (45) + severe velocity (45) + repeated declines (35) -> capped 100
    block_res = engine.evaluate(
        RiskContext(
            amount=Decimal("25000.00"),
            currency="USD",
            merchant_category="gift_cards",
            merchant_country="US",
            customer_country="DE",
            recent_tx_count_window=12,
            recent_failed_count_window=4,
            occurred_at=datetime(2026, 12, 21, 2, 30, tzinfo=UTC),
        )
    )
    assert block_res.score == 100
    assert block_res.risk_level == RiskLevel.CRITICAL
    assert block_res.recommended_action == "block"
    codes = {t.rule_code for t in block_res.triggered_rules}
    assert "EXTREME_HIGH_AMOUNT" in codes
    assert "SEVERE_VELOCITY_BURST" in codes
    assert "REPEATED_DECLINE_TESTING" in codes
