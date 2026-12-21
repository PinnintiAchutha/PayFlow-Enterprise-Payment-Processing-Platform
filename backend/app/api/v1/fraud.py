"""Fraud detection, alert investigation, and risk reporting REST endpoints."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import FraudAlertStatus, RiskLevel
from app.core.database import get_db
from app.fraud.service import FraudService
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.fraud import (
    FraudAlertAssignRequest,
    FraudAlertFilter,
    FraudAlertResponse,
    FraudAlertTransitionRequest,
    RiskEvaluationRequest,
    RiskEvaluationResponse,
    RiskReportResponse,
    TriggeredRuleResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/fraud", tags=["Fraud Detection & Risk"])


@router.post("/evaluate", response_model=SuccessResponse[RiskEvaluationResponse])
def evaluate_risk(
    payload: RiskEvaluationRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[RiskEvaluationResponse]:
    """Run PayFlow deterministic fraud rules on a proposed transaction payload."""
    svc = FraudService(db, settings=settings)
    evaluation, alert = svc.evaluate_payment_risk(
        amount=payload.amount,
        currency=payload.currency.value,
        merchant_id=payload.merchant_id,
        customer_user_id=payload.customer_user_id,
        payment_method=payload.payment_method.value,
        customer_country_override=payload.customer_country,
        persist_alert=payload.persist_alert,
    )
    if alert is not None:
        db.commit()

    result = RiskEvaluationResponse(
        score=evaluation.score,
        risk_level=evaluation.risk_level,
        recommended_action=evaluation.recommended_action,
        triggered_rules=[
            TriggeredRuleResponse(
                rule_code=rule.rule_code,
                weight=rule.weight,
                severity=rule.severity,
                reason=rule.reason,
            )
            for rule in evaluation.triggered_rules
        ],
        alert=FraudAlertResponse.from_alert(alert) if alert is not None else None,
    )
    return SuccessResponse(
        message="Risk evaluation completed.",
        data=result,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/alerts", response_model=PaginatedResponse[FraudAlertResponse])
def list_fraud_alerts(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: FraudAlertStatus | None = Query(default=None),
    risk_level: RiskLevel | None = Query(default=None),
    merchant_id: str | None = Query(default=None),
    user_id: str | None = Query(default=None),
    assigned_analyst_id: str | None = Query(default=None),
    min_score: int | None = Query(default=None, ge=0, le=100),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[FraudAlertResponse]:
    """List fraud alerts with filtering and pagination."""
    pagination = PaginationParams(page=page, page_size=page_size)
    rows, total = FraudService(db, settings=settings).list_alerts(
        offset=pagination.offset,
        limit=pagination.page_size,
        filters=FraudAlertFilter(
            status=status,
            risk_level=risk_level,
            merchant_id=merchant_id,
            user_id=user_id,
            assigned_analyst_id=assigned_analyst_id,
            min_score=min_score,
        ),
    )
    return PaginatedResponse(
        items=[FraudAlertResponse.from_alert(row) for row in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/alerts/{alert_id}", response_model=SuccessResponse[FraudAlertResponse])
def get_fraud_alert(
    alert_id: str,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[FraudAlertResponse]:
    """Fetch full details for a single fraud alert."""
    alert = FraudService(db, settings=settings).get_alert(alert_id)
    return SuccessResponse(
        message="Fraud alert retrieved.",
        data=FraudAlertResponse.from_alert(alert),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/alerts/{alert_id}/assign", response_model=SuccessResponse[FraudAlertResponse])
def assign_fraud_alert(
    alert_id: str,
    payload: FraudAlertAssignRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_INVESTIGATE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[FraudAlertResponse]:
    """Assign an analyst to investigate a fraud alert."""
    alert = FraudService(db, settings=settings).assign_analyst(
        alert_id=alert_id,
        analyst_user_id=payload.analyst_user_id,
        notes=payload.notes,
    )
    db.commit()
    return SuccessResponse(
        message="Fraud alert assigned to analyst.",
        data=FraudAlertResponse.from_alert(alert),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/alerts/{alert_id}/transition", response_model=SuccessResponse[FraudAlertResponse])
def transition_fraud_alert(
    alert_id: str,
    payload: FraudAlertTransitionRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_INVESTIGATE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[FraudAlertResponse]:
    """Update investigation status and record analyst resolution notes."""
    alert = FraudService(db, settings=settings).transition_alert(
        alert_id=alert_id,
        target_status=payload.target_status,
        actor_user_id=principal.user.id,
        resolution_notes=payload.resolution_notes,
    )
    db.commit()
    return SuccessResponse(
        message=f"Fraud alert transitioned to {alert.status}.",
        data=FraudAlertResponse.from_alert(alert),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/report", response_model=SuccessResponse[RiskReportResponse])
def get_risk_report(
    request: Request,
    merchant_id: str | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[RiskReportResponse]:
    """Return aggregated fraud alert statistics and disposition metrics."""
    report = FraudService(db, settings=settings).get_risk_report(merchant_id=merchant_id)
    return SuccessResponse(
        message="Risk report generated.",
        data=report,
        request_id=getattr(request.state, "request_id", None),
    )
