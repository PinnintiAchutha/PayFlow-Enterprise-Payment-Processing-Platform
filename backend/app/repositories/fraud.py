"""Repository queries and aggregations for fraud alerts and risk signals."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import FraudAlertStatus, PaymentStatus, RiskLevel
from app.models.finance_compliance import FraudAlert
from app.models.payments_wallets import Payment, Refund
from app.repositories.base import BaseRepository


class FraudAlertRepository(BaseRepository[FraudAlert]):
    """Data access layer for fraud alerts and behavioral velocity metrics."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, FraudAlert)

    def get_by_reference(self, alert_reference: str) -> FraudAlert | None:
        """Look up a fraud alert by its external reference."""
        stmt = select(FraudAlert).where(FraudAlert.alert_reference == alert_reference)
        return self.session.execute(stmt).scalar_one_or_none()

    def list_alerts(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        status: FraudAlertStatus | None = None,
        risk_level: RiskLevel | None = None,
        merchant_id: str | None = None,
        user_id: str | None = None,
        assigned_analyst_id: str | None = None,
        min_score: int | None = None,
    ) -> tuple[list[FraudAlert], int]:
        """List fraud alerts matching optional investigation and risk filters."""
        filters = self._build_filters(
            status=status,
            risk_level=risk_level,
            merchant_id=merchant_id,
            user_id=user_id,
            assigned_analyst_id=assigned_analyst_id,
            min_score=min_score,
        )
        return self.list_paginated(
            offset=offset,
            limit=limit,
            filters=filters,
            order_by=FraudAlert.created_at.desc(),
        )

    def count_recent_customer_payments(self, customer_user_id: str, since: datetime) -> int:
        """Count payment attempts initiated by a customer since ``since``."""
        stmt = (
            select(func.count())
            .select_from(Payment)
            .where(
                Payment.customer_user_id == customer_user_id,
                Payment.created_at >= since,
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def count_recent_customer_failures(self, customer_user_id: str, since: datetime) -> int:
        """Count failed payments by a customer since ``since``."""
        stmt = (
            select(func.count())
            .select_from(Payment)
            .where(
                Payment.customer_user_id == customer_user_id,
                Payment.status == PaymentStatus.FAILED.value,
                Payment.created_at >= since,
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def count_recent_customer_refunds(self, customer_user_id: str, since: datetime) -> int:
        """Count refunds linked to a customer's payments since ``since``."""
        stmt = (
            select(func.count())
            .select_from(Refund)
            .join(Payment, Refund.payment_id == Payment.id)
            .where(
                Payment.customer_user_id == customer_user_id,
                Refund.created_at >= since,
            )
        )
        return int(self.session.execute(stmt).scalar_one())

    def summarize_alerts(
        self,
        *,
        merchant_id: str | None = None,
    ) -> dict[str, object]:
        """Compute grouped fraud alert counts and score statistics."""
        base_filters = [FraudAlert.merchant_id == merchant_id] if merchant_id else []

        status_stmt = select(FraudAlert.status, func.count()).group_by(FraudAlert.status)
        level_stmt = select(FraudAlert.risk_level, func.count()).group_by(FraudAlert.risk_level)
        stats_stmt = select(func.count(), func.avg(FraudAlert.risk_score)).select_from(FraudAlert)

        for cond in base_filters:
            status_stmt = status_stmt.where(cond)
            level_stmt = level_stmt.where(cond)
            stats_stmt = stats_stmt.where(cond)

        status_counts = {
            row[0]: int(row[1]) for row in self.session.execute(status_stmt).all()
        }
        level_counts = {
            row[0]: int(row[1]) for row in self.session.execute(level_stmt).all()
        }
        total_count, avg_score = self.session.execute(stats_stmt).one()
        return {
            "total_alerts": int(total_count or 0),
            "average_risk_score": float(avg_score or 0.0),
            "status_counts": status_counts,
            "level_counts": level_counts,
        }

    @staticmethod
    def _build_filters(
        *,
        status: FraudAlertStatus | None = None,
        risk_level: RiskLevel | None = None,
        merchant_id: str | None = None,
        user_id: str | None = None,
        assigned_analyst_id: str | None = None,
        min_score: int | None = None,
    ) -> list[object]:
        filters: list[object] = []
        if status is not None:
            filters.append(FraudAlert.status == status.value)
        if risk_level is not None:
            filters.append(FraudAlert.risk_level == risk_level.value)
        if merchant_id is not None:
            filters.append(FraudAlert.merchant_id == merchant_id)
        if user_id is not None:
            filters.append(FraudAlert.user_id == user_id)
        if assigned_analyst_id is not None:
            filters.append(FraudAlert.assigned_analyst_id == assigned_analyst_id)
        if min_score is not None:
            filters.append(FraudAlert.risk_score >= min_score)
        return filters
