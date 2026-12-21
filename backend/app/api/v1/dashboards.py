"""Role-scoped Admin, Merchant, and Customer dashboard endpoints."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.core.database import get_db
from app.schemas.common import SuccessResponse
from app.schemas.dashboards import (
    AdminDashboardResponse,
    CustomerDashboardResponse,
    MerchantDashboardResponse,
)
from app.security.dependencies import (
    AuthPrincipal,
    get_current_principal,
    require_permissions,
)
from app.security.rbac import PermissionCode
from app.services.dashboard_service import DashboardService

router = APIRouter(prefix="/dashboards", tags=["Dashboards"])

_PRIVILEGED_MERCHANT_DASH_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)


@router.get("/admin", response_model=SuccessResponse[AdminDashboardResponse])
def get_admin_dashboard(
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    db: Session = Depends(get_db),
) -> SuccessResponse[AdminDashboardResponse]:
    """Return platform-wide metrics for administrators and system monitoring."""
    data = DashboardService(db).get_admin_dashboard(viewer_user_id=principal.user.id)
    return SuccessResponse(
        message="Admin dashboard retrieved.",
        data=data,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/merchant", response_model=SuccessResponse[MerchantDashboardResponse])
def get_merchant_dashboard(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantDashboardResponse]:
    """Return merchant operational metrics scoped to the caller or specified merchant."""
    is_privileged = bool(principal.roles & _PRIVILEGED_MERCHANT_DASH_ROLES)
    data = DashboardService(db).get_merchant_dashboard(
        owner_user_id=principal.user.id,
        merchant_id=merchant_id,
        is_privileged_viewer=is_privileged,
    )
    return SuccessResponse(
        message="Merchant dashboard retrieved.",
        data=data,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/customer", response_model=SuccessResponse[CustomerDashboardResponse])
def get_customer_dashboard(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> SuccessResponse[CustomerDashboardResponse]:
    """Return personal wallets, spending totals, refunds, and recent payments."""
    data = DashboardService(db).get_customer_dashboard(customer_user_id=principal.user.id)
    return SuccessResponse(
        message="Customer dashboard retrieved.",
        data=data,
        request_id=getattr(request.state, "request_id", None),
    )
