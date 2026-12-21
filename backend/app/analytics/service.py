"""Role-scoped Reporting and Analytics orchestration service."""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session

from app.analytics.exporters import ReportExporter
from app.analytics.queries import AnalyticsQueryEngine
from app.core.constants import UserRole
from app.core.exceptions import AuthorizationError, ValidationError
from app.repositories.users_merchants import MerchantRepository
from app.schemas.analytics import (
    DailyPaymentReportResponse,
    ExecutiveReportSnapshot,
    MerchantPerformanceReportResponse,
    MonthlyTransactionReportResponse,
    PaymentSuccessRateResponse,
    RefundAnalyticsResponse,
)
from app.services.base import BaseService

_PRIVILEGED_REPORT_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)


class AnalyticsService(BaseService):
    """Validates date scopes, enforces merchant RBAC, and exports CSV/PDF reports."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.engine = AnalyticsQueryEngine(session)
        self.merchants = MerchantRepository(session)

    def _resolve_merchant_scope(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        requested_merchant_id: str | None,
    ) -> str | None:
        if actor_roles & _PRIVILEGED_REPORT_ROLES:
            return requested_merchant_id

        owned = self.merchants.list_by_owner(actor_id)
        owned_ids = {m.id for m in owned}
        if requested_merchant_id is not None:
            if requested_merchant_id not in owned_ids:
                raise AuthorizationError("Cannot access analytics for another merchant.")
            return requested_merchant_id
        return owned[0].id if owned else "__no_owned_merchant__"

    @staticmethod
    def _validate_date_range(
        date_from: date | None,
        date_to: date | None,
    ) -> tuple[date, date]:
        end = date_to or datetime.now(UTC).date()
        start = date_from or (end - timedelta(days=29))
        if end < start:
            raise ValidationError("date_to cannot be earlier than date_from.")
        if (end - start).days > 366:
            raise ValidationError("Requested analytics date span cannot exceed 366 days.")
        return start, end

    def daily_payment_report(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        date_from: date | None = None,
        date_to: date | None = None,
        merchant_id: str | None = None,
    ) -> DailyPaymentReportResponse:
        """Generate daily payment performance report within validated range."""
        start, end = self._validate_date_range(date_from, date_to)
        scoped_merch = self._resolve_merchant_scope(
            actor_id=actor_id,
            actor_roles=actor_roles,
            requested_merchant_id=merchant_id,
        )
        return self.engine.get_daily_payment_report(
            date_from=start,
            date_to=end,
            merchant_id=scoped_merch,
        )

    def monthly_transaction_report(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        months: int = 6,
        merchant_id: str | None = None,
    ) -> MonthlyTransactionReportResponse:
        """Generate multi-month transaction rollup report."""
        scoped_merch = self._resolve_merchant_scope(
            actor_id=actor_id,
            actor_roles=actor_roles,
            requested_merchant_id=merchant_id,
        )
        return self.engine.get_monthly_transaction_report(
            months=months,
            merchant_id=scoped_merch,
        )

    def merchant_performance_report(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
        limit: int = 50,
    ) -> MerchantPerformanceReportResponse:
        """Generate merchant leaderboard/performance metrics."""
        scoped_merch = self._resolve_merchant_scope(
            actor_id=actor_id,
            actor_roles=actor_roles,
            requested_merchant_id=merchant_id,
        )
        return self.engine.get_merchant_performance(merchant_id=scoped_merch, limit=limit)

    def refund_analytics(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
    ) -> RefundAnalyticsResponse:
        """Generate full vs partial refund and disposition analytics."""
        scoped_merch = self._resolve_merchant_scope(
            actor_id=actor_id,
            actor_roles=actor_roles,
            requested_merchant_id=merchant_id,
        )
        return self.engine.get_refund_analytics(merchant_id=scoped_merch)

    def payment_success_rate(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
    ) -> PaymentSuccessRateResponse:
        """Generate approval rates segmented by payment method."""
        scoped_merch = self._resolve_merchant_scope(
            actor_id=actor_id,
            actor_roles=actor_roles,
            requested_merchant_id=merchant_id,
        )
        return self.engine.get_payment_success_rate(merchant_id=scoped_merch)

    def build_executive_snapshot(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        date_from: date | None = None,
        date_to: date | None = None,
        merchant_id: str | None = None,
    ) -> ExecutiveReportSnapshot:
        """Assemble executive snapshot for PDF or CSV export."""
        start, end = self._validate_date_range(date_from, date_to)
        scoped_merch = self._resolve_merchant_scope(
            actor_id=actor_id,
            actor_roles=actor_roles,
            requested_merchant_id=merchant_id,
        )
        return ExecutiveReportSnapshot(
            generated_at=datetime.now(UTC),
            merchant_id=scoped_merch,
            date_from=start,
            date_to=end,
            daily_report=self.engine.get_daily_payment_report(
                date_from=start,
                date_to=end,
                merchant_id=scoped_merch,
            ),
            refund_analytics=self.engine.get_refund_analytics(merchant_id=scoped_merch),
            success_rate=self.engine.get_payment_success_rate(merchant_id=scoped_merch),
        )

    def export_summary(
        self,
        *,
        export_format: str,
        actor_id: str,
        actor_roles: frozenset[str],
        date_from: date | None = None,
        date_to: date | None = None,
        merchant_id: str | None = None,
    ) -> tuple[bytes, str, str]:
        """Return ``(content_bytes, media_type, filename)`` for CSV or PDF summary export."""
        snapshot = self.build_executive_snapshot(
            actor_id=actor_id,
            actor_roles=actor_roles,
            date_from=date_from,
            date_to=date_to,
            merchant_id=merchant_id,
        )
        if export_format == "pdf":
            pdf_bytes = ReportExporter.executive_summary_to_pdf(snapshot)
            return pdf_bytes, "application/pdf", "payflow_executive_summary.pdf"
        csv_text = ReportExporter.daily_report_to_csv(snapshot.daily_report)
        return csv_text.encode("utf-8"), "text/csv; charset=utf-8", "payflow_daily_report.csv"

    def export_merchant_performance(
        self,
        *,
        export_format: str,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
    ) -> tuple[bytes, str, str]:
        """Export merchant scorecard report as CSV or PDF."""
        report = self.merchant_performance_report(
            actor_id=actor_id,
            actor_roles=actor_roles,
            merchant_id=merchant_id,
        )
        if export_format == "pdf":
            pdf_bytes = ReportExporter.merchant_performance_to_pdf(
                report,
                generated_at=datetime.now(UTC),
            )
            return pdf_bytes, "application/pdf", "payflow_merchant_performance.pdf"
        csv_text = ReportExporter.merchant_performance_to_csv(report)
        return csv_text.encode("utf-8"), "text/csv; charset=utf-8", "payflow_merchants.csv"
