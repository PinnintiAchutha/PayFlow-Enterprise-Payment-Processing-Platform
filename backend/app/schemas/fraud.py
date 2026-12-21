"""Pydantic schemas for fraud scoring, alert investigation, and risk reporting."""

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from app.core.constants import Currency, FraudAlertStatus, PaymentMethod, RiskLevel
from app.schemas.common import PayFlowBaseSchema


class TriggeredRuleResponse(PayFlowBaseSchema):
    """Individual fraud rule match recorded during risk evaluation."""

    rule_code: str
    weight: int
    severity: str
    reason: str


class FraudAlertResponse(PayFlowBaseSchema):
    """Serialized fraud alert returned to analysts, admins, or merchants."""

    id: str
    alert_reference: str
    payment_id: str | None = None
    user_id: str | None = None
    merchant_id: str | None = None
    risk_score: int
    risk_level: RiskLevel
    triggered_rules: list[TriggeredRuleResponse] = Field(default_factory=list)
    status: FraudAlertStatus
    assigned_analyst_id: str | None = None
    resolution_notes: str | None = None
    resolved_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @classmethod
    def from_alert(cls, alert: Any) -> "FraudAlertResponse":
        """Build response schema from an ORM FraudAlert instance."""
        try:
            raw_rules = json.loads(alert.triggered_rules_json or "[]")
        except json.JSONDecodeError:
            raw_rules = []
        rules = [TriggeredRuleResponse.model_validate(item) for item in raw_rules]
        return cls(
            id=alert.id,
            alert_reference=alert.alert_reference,
            payment_id=alert.payment_id,
            user_id=alert.user_id,
            merchant_id=alert.merchant_id,
            risk_score=alert.risk_score,
            risk_level=RiskLevel(alert.risk_level),
            triggered_rules=rules,
            status=FraudAlertStatus(alert.status),
            assigned_analyst_id=alert.assigned_analyst_id,
            resolution_notes=alert.resolution_notes,
            resolved_at=alert.resolved_at,
            created_at=alert.created_at,
            updated_at=alert.updated_at,
        )


class RiskEvaluationRequest(PayFlowBaseSchema):
    """Dry-run or live risk scoring simulation payload."""

    amount: Decimal = Field(gt=Decimal("0"))
    currency: Currency = Currency.USD
    merchant_id: str
    customer_user_id: str
    payment_method: PaymentMethod = PaymentMethod.SIMULATED_CARD
    customer_country: str | None = Field(default=None, min_length=2, max_length=2)
    persist_alert: bool = False

    @field_validator("customer_country")
    @classmethod
    def normalize_country(cls, value: str | None) -> str | None:
        """Uppercase ISO country code when provided."""
        return value.upper() if value else None


class RiskEvaluationResponse(PayFlowBaseSchema):
    """Outcome of running the PayFlow fraud rules engine."""

    score: int
    risk_level: RiskLevel
    recommended_action: str
    triggered_rules: list[TriggeredRuleResponse] = Field(default_factory=list)
    alert: FraudAlertResponse | None = None


class FraudAlertAssignRequest(PayFlowBaseSchema):
    """Payload to assign a fraud alert to a risk analyst."""

    analyst_user_id: str
    notes: str | None = Field(default=None, max_length=1000)


class FraudAlertTransitionRequest(PayFlowBaseSchema):
    """Payload to update investigation status and resolution notes on an alert."""

    target_status: FraudAlertStatus
    resolution_notes: str | None = Field(default=None, max_length=2000)


class FraudAlertFilter(PayFlowBaseSchema):
    """Filter criteria for fraud alert queries."""

    status: FraudAlertStatus | None = None
    risk_level: RiskLevel | None = None
    merchant_id: str | None = None
    user_id: str | None = None
    assigned_analyst_id: str | None = None
    min_score: int | None = Field(default=None, ge=0, le=100)


class RiskReportResponse(PayFlowBaseSchema):
    """Aggregated fraud detection and alert disposition metrics."""

    total_alerts: int
    open_alerts: int
    investigating_alerts: int
    escalated_alerts: int
    confirmed_fraud_alerts: int
    false_positive_alerts: int
    resolved_alerts: int
    critical_alerts: int
    high_alerts: int
    medium_alerts: int
    low_alerts: int
    average_risk_score: Decimal
    confirmed_fraud_rate_percent: Decimal
