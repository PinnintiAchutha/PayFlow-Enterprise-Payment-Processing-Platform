"""Fraud detection evaluation, alert persistence, and investigation workflow service."""

import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import FraudAlertStatus, PaymentMethod, RiskLevel
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount
from app.fraud.rules import FraudRuleEngine, RiskContext, RiskEvaluation
from app.models.auth import User
from app.models.finance_compliance import FraudAlert
from app.models.users_merchants import Customer, Merchant
from app.repositories.fraud import FraudAlertRepository
from app.schemas.fraud import (
    FraudAlertFilter,
    RiskReportResponse,
)
from app.services.base import BaseService

VALID_FRAUD_ALERT_TRANSITIONS: dict[FraudAlertStatus, frozenset[FraudAlertStatus]] = {
    FraudAlertStatus.OPEN: frozenset(
        {
            FraudAlertStatus.INVESTIGATING,
            FraudAlertStatus.ESCALATED,
            FraudAlertStatus.CONFIRMED_FRAUD,
            FraudAlertStatus.FALSE_POSITIVE,
            FraudAlertStatus.RESOLVED,
        }
    ),
    FraudAlertStatus.INVESTIGATING: frozenset(
        {
            FraudAlertStatus.ESCALATED,
            FraudAlertStatus.CONFIRMED_FRAUD,
            FraudAlertStatus.FALSE_POSITIVE,
            FraudAlertStatus.RESOLVED,
        }
    ),
    FraudAlertStatus.ESCALATED: frozenset(
        {
            FraudAlertStatus.INVESTIGATING,
            FraudAlertStatus.CONFIRMED_FRAUD,
            FraudAlertStatus.FALSE_POSITIVE,
            FraudAlertStatus.RESOLVED,
        }
    ),
    FraudAlertStatus.CONFIRMED_FRAUD: frozenset(
        {
            FraudAlertStatus.RESOLVED,
            FraudAlertStatus.INVESTIGATING,
        }
    ),
    FraudAlertStatus.FALSE_POSITIVE: frozenset(
        {
            FraudAlertStatus.RESOLVED,
            FraudAlertStatus.INVESTIGATING,
        }
    ),
    FraudAlertStatus.RESOLVED: frozenset({FraudAlertStatus.INVESTIGATING}),
}

TERMINAL_OR_DECIDED_STATUSES = frozenset(
    {
        FraudAlertStatus.CONFIRMED_FRAUD,
        FraudAlertStatus.FALSE_POSITIVE,
        FraudAlertStatus.RESOLVED,
    }
)


class FraudService(BaseService):
    """Coordinates risk scoring, alert creation, analyst workflows, and risk metrics."""

    def __init__(
        self,
        session: Session,
        *,
        settings: Settings | None = None,
        rule_engine: FraudRuleEngine | None = None,
    ) -> None:
        super().__init__(session)
        self.settings = settings or get_settings()
        self.alerts = FraudAlertRepository(session)
        self.engine = rule_engine or FraudRuleEngine(
            review_threshold=self.settings.fraud_review_score,
            auto_block_threshold=self.settings.fraud_auto_block_score,
        )

    def build_risk_context(
        self,
        *,
        amount: Decimal,
        currency: str,
        merchant: Merchant,
        customer_user_id: str,
        payment_method: str = PaymentMethod.SIMULATED_CARD.value,
        customer_country_override: str | None = None,
        occurred_at: datetime | None = None,
    ) -> RiskContext:
        """Assemble behavioral and profile signals for a prospective transaction."""
        now = occurred_at or datetime.now(UTC)
        user = self.session.execute(
            select(User).where(User.id == customer_user_id)
        ).scalar_one_or_none()
        if user is None:
            raise NotFoundError(
                "Customer user not found for risk evaluation.",
                details={"customer_user_id": customer_user_id},
            )

        customer_profile = self.session.execute(
            select(Customer).where(
                Customer.user_id == customer_user_id,
                Customer.is_deleted.is_(False),
            )
        ).scalar_one_or_none()

        created_at = user.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        account_age_hours = max(0.0, (now - created_at).total_seconds() / 3600.0)

        velocity_since = now - timedelta(minutes=self.settings.fraud_velocity_window_minutes)
        refund_since = now - timedelta(days=30)

        recent_tx_count = self.alerts.count_recent_customer_payments(
            customer_user_id, velocity_since
        )
        recent_failed_count = self.alerts.count_recent_customer_failures(
            customer_user_id, velocity_since
        )
        recent_refund_count = self.alerts.count_recent_customer_refunds(
            customer_user_id, refund_since
        )

        customer_country = customer_country_override or (
            customer_profile.country_code if customer_profile is not None else None
        )

        return RiskContext(
            amount=amount,
            currency=currency,
            merchant_category=merchant.business_category,
            merchant_country=merchant.country_code,
            customer_country=customer_country,
            customer_account_age_hours=account_age_hours,
            recent_tx_count_window=recent_tx_count,
            recent_failed_count_window=recent_failed_count,
            recent_refund_count_30d=recent_refund_count,
            high_amount_threshold=self.settings.fraud_high_amount_threshold,
            velocity_max_count=self.settings.fraud_velocity_max_count,
            occurred_at=now,
            payment_method=payment_method,
        )

    def evaluate_payment_risk(
        self,
        *,
        amount: Decimal,
        currency: str,
        merchant_id: str,
        customer_user_id: str,
        payment_id: str | None = None,
        payment_method: str = PaymentMethod.SIMULATED_CARD.value,
        customer_country_override: str | None = None,
        persist_alert: bool = True,
        occurred_at: datetime | None = None,
    ) -> tuple[RiskEvaluation, FraudAlert | None]:
        """Run deterministic fraud rules and create a FraudAlert for review/block signals."""
        merchant = self.session.execute(
            select(Merchant).where(
                Merchant.id == merchant_id,
                Merchant.is_deleted.is_(False),
            )
        ).scalar_one_or_none()
        if merchant is None:
            raise NotFoundError("Merchant not found.", details={"merchant_id": merchant_id})

        ctx = self.build_risk_context(
            amount=amount,
            currency=currency,
            merchant=merchant,
            customer_user_id=customer_user_id,
            payment_method=payment_method,
            customer_country_override=customer_country_override,
            occurred_at=occurred_at,
        )
        evaluation = self.engine.evaluate(ctx)

        alert: FraudAlert | None = None
        if persist_alert and evaluation.recommended_action in {"review", "block"}:
            alert = self.create_alert_from_evaluation(
                evaluation=evaluation,
                merchant_id=merchant.id,
                user_id=customer_user_id,
                payment_id=payment_id,
            )

        return evaluation, alert

    def create_alert_from_evaluation(
        self,
        *,
        evaluation: RiskEvaluation,
        merchant_id: str | None,
        user_id: str | None,
        payment_id: str | None = None,
    ) -> FraudAlert:
        """Persist a FraudAlert from a completed RiskEvaluation."""
        initial_status = (
            FraudAlertStatus.ESCALATED.value
            if evaluation.recommended_action == "block"
            else FraudAlertStatus.OPEN.value
        )
        serialized_rules = json.dumps([asdict(rule) for rule in evaluation.triggered_rules])
        alert = FraudAlert(
            alert_reference=generate_reference("frd"),
            payment_id=payment_id,
            user_id=user_id,
            merchant_id=merchant_id,
            risk_score=evaluation.score,
            risk_level=evaluation.risk_level.value,
            triggered_rules_json=serialized_rules,
            status=initial_status,
        )
        return self.alerts.create(alert)

    def get_alert(self, alert_id: str, *, merchant_scope_id: str | None = None) -> FraudAlert:
        """Fetch an alert by ID with optional merchant ownership scoping."""
        alert = self.alerts.get_or_404(alert_id, resource_name="FraudAlert")
        if merchant_scope_id is not None and alert.merchant_id != merchant_scope_id:
            raise NotFoundError("FraudAlert not found.", details={"id": alert_id})
        return alert

    def list_alerts(
        self,
        *,
        offset: int,
        limit: int,
        filters: FraudAlertFilter | None = None,
    ) -> tuple[list[FraudAlert], int]:
        """List paginated fraud alerts matching optional filters."""
        flt = filters or FraudAlertFilter()
        return self.alerts.list_alerts(
            offset=offset,
            limit=limit,
            status=flt.status,
            risk_level=flt.risk_level,
            merchant_id=flt.merchant_id,
            user_id=flt.user_id,
            assigned_analyst_id=flt.assigned_analyst_id,
            min_score=flt.min_score,
        )

    def assign_analyst(
        self,
        *,
        alert_id: str,
        analyst_user_id: str,
        notes: str | None = None,
    ) -> FraudAlert:
        """Assign an alert to an active analyst and move open alerts into investigation."""
        alert = self.alerts.get_or_404(alert_id, resource_name="FraudAlert")
        analyst = self.session.execute(
            select(User).where(User.id == analyst_user_id, User.is_active.is_(True))
        ).scalar_one_or_none()
        if analyst is None:
            raise NotFoundError(
                "Assigned analyst user not found or inactive.",
                details={"analyst_user_id": analyst_user_id},
            )

        alert.assigned_analyst_id = analyst.id
        if alert.status == FraudAlertStatus.OPEN.value:
            alert.status = FraudAlertStatus.INVESTIGATING.value
        if notes:
            alert.resolution_notes = self._append_note(alert.resolution_notes, notes)
        return self.alerts.save(alert)

    def transition_alert(
        self,
        *,
        alert_id: str,
        target_status: FraudAlertStatus,
        actor_user_id: str,
        resolution_notes: str | None = None,
    ) -> FraudAlert:
        """Advance a fraud alert through the analyst investigation lifecycle."""
        alert = self.alerts.get_or_404(alert_id, resource_name="FraudAlert")
        current_status = FraudAlertStatus(alert.status)

        allowed_targets = VALID_FRAUD_ALERT_TRANSITIONS.get(current_status, frozenset())
        if target_status not in allowed_targets:
            raise ConflictError(
                f"Cannot transition fraud alert from '{current_status.value}' "
                f"to '{target_status.value}'.",
                details={
                    "current_status": current_status.value,
                    "target_status": target_status.value,
                },
            )

        cleaned_notes = resolution_notes.strip() if resolution_notes else ""
        if target_status in TERMINAL_OR_DECIDED_STATUSES and not cleaned_notes:
            raise ValidationError(
                "Resolution notes are required when finalizing or resolving a fraud alert.",
                details={"target_status": target_status.value},
            )

        if alert.assigned_analyst_id is None:
            alert.assigned_analyst_id = actor_user_id

        alert.status = target_status.value
        if cleaned_notes:
            alert.resolution_notes = self._append_note(alert.resolution_notes, cleaned_notes)

        if target_status in TERMINAL_OR_DECIDED_STATUSES:
            alert.resolved_at = datetime.now(UTC)
        elif target_status == FraudAlertStatus.INVESTIGATING:
            alert.resolved_at = None

        return self.alerts.save(alert)

    def get_risk_report(self, *, merchant_id: str | None = None) -> RiskReportResponse:
        """Aggregate fraud alert metrics and disposition ratios."""
        summary = self.alerts.summarize_alerts(merchant_id=merchant_id)
        status_counts: dict[str, int] = summary["status_counts"]  # type: ignore[assignment]
        level_counts: dict[str, int] = summary["level_counts"]  # type: ignore[assignment]
        total = int(summary["total_alerts"])  # type: ignore[arg-type]
        confirmed = status_counts.get(FraudAlertStatus.CONFIRMED_FRAUD.value, 0)

        avg_score = quantize_amount(f"{summary['average_risk_score']:.4f}")
        confirmed_rate = (
            quantize_amount((Decimal(confirmed) / Decimal(total)) * Decimal("100"))
            if total > 0
            else Decimal("0.00")
        )

        return RiskReportResponse(
            total_alerts=total,
            open_alerts=status_counts.get(FraudAlertStatus.OPEN.value, 0),
            investigating_alerts=status_counts.get(FraudAlertStatus.INVESTIGATING.value, 0),
            escalated_alerts=status_counts.get(FraudAlertStatus.ESCALATED.value, 0),
            confirmed_fraud_alerts=confirmed,
            false_positive_alerts=status_counts.get(FraudAlertStatus.FALSE_POSITIVE.value, 0),
            resolved_alerts=status_counts.get(FraudAlertStatus.RESOLVED.value, 0),
            critical_alerts=level_counts.get(RiskLevel.CRITICAL.value, 0),
            high_alerts=level_counts.get(RiskLevel.HIGH.value, 0),
            medium_alerts=level_counts.get(RiskLevel.MEDIUM.value, 0),
            low_alerts=level_counts.get(RiskLevel.LOW.value, 0),
            average_risk_score=avg_score,
            confirmed_fraud_rate_percent=confirmed_rate,
        )

    @staticmethod
    def _append_note(existing: str | None, addition: str) -> str:
        if not existing:
            return addition
        return f"{existing}\n---\n{addition}"
