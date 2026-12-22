"""Financial reporting, analytics breakdowns, and CSV/PDF export endpoints."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.analytics.service import AnalyticsService
from app.core.database import get_db
from app.schemas.analytics import (
    DailyPaymentReportResponse,
    MerchantPerformanceReportResponse,
    MonthlyTransactionReportResponse,
    PaymentSuccessRateResponse,
    RefundAnalyticsResponse,
)
from app.schemas.common import SuccessResponse
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/reports", tags=["Reporting & Analytics"])


@router.get("/daily", response_model=SuccessResponse[DailyPaymentReportResponse])
def get_daily_report(
    request: Request,
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[DailyPaymentReportResponse]:
    """Return day-by-day payment and refund volume analytics."""
    report = AnalyticsService(db).daily_payment_report(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        date_from=date_from,
        date_to=date_to,
        merchant_id=merchant_id,
    )
    return SuccessResponse(
        message="Daily payment report generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/monthly", response_model=SuccessResponse[MonthlyTransactionReportResponse])
def get_monthly_report(
    request: Request,
    months: int = Query(default=6, ge=1, le=24),
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MonthlyTransactionReportResponse]:
    """Return monthly transaction, fee, refund, and settlement rollups."""
    report = AnalyticsService(db).monthly_transaction_report(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        months=months,
        merchant_id=merchant_id,
    )
    return SuccessResponse(
        message="Monthly transaction report generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/merchants", response_model=SuccessResponse[MerchantPerformanceReportResponse])
def get_merchant_performance(
    request: Request,
    merchant_id: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantPerformanceReportResponse]:
    """Return merchant performance leaderboard and approval/refund ratios."""
    report = AnalyticsService(db).merchant_performance_report(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
        limit=limit,
    )
    return SuccessResponse(
        message="Merchant performance report generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/refunds", response_model=SuccessResponse[RefundAnalyticsResponse])
def get_refund_analytics(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[RefundAnalyticsResponse]:
    """Return refund type breakdown and refund-to-gross volume ratio."""
    report = AnalyticsService(db).refund_analytics(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
    )
    return SuccessResponse(
        message="Refund analytics generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/success-rate", response_model=SuccessResponse[PaymentSuccessRateResponse])
def get_success_rate_analytics(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[PaymentSuccessRateResponse]:
    """Return approval rates segmented by payment method."""
    report = AnalyticsService(db).payment_success_rate(
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
    )
    return SuccessResponse(
        message="Payment success rate analytics generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/summary/export")
def export_executive_summary(
    format: Literal["pdf", "csv"] = Query(default="pdf"),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_EXPORT)),
    db: Session = Depends(get_db),
) -> Response:
    """Download formatted executive summary report as PDF or CSV."""
    content, media_type, filename = AnalyticsService(db).export_summary(
        export_format=format,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        date_from=date_from,
        date_to=date_to,
        merchant_id=merchant_id,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/merchants/export")
def export_merchant_performance(
    format: Literal["pdf", "csv"] = Query(default="csv"),
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_EXPORT)),
    db: Session = Depends(get_db),
) -> Response:
    """Download merchant performance report as PDF or CSV."""
    content, media_type, filename = AnalyticsService(db).export_merchant_performance(
        export_format=format,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        merchant_id=merchant_id,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
