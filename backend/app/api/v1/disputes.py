"""Chargeback dispute lifecycle, representment evidence, and ratio REST endpoints."""

import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import Currency, PaymentStatus, UserRole
from app.core.database import get_db
from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError
from app.fraud.disputes import DisputeCase, DisputeCaseManager
from app.models.payments_wallets import Payment
from app.repositories.users_merchants import MerchantRepository
from app.schemas.common import SuccessResponse
from app.schemas.disputes import (
    DisputeCaseResponse,
    DisputeEvidenceRequest,
    DisputeOpenRequest,
    DisputeResolveRequest,
    MerchantDisputeRatioResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/disputes", tags=["Disputes & Chargebacks"])

_MANAGER_LOCK = threading.Lock()
_DISPUTE_MANAGER = DisputeCaseManager()

_PRIVILEGED_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.RISK_ANALYST.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.AUDITOR.value,
    }
)


def reset_disputes_for_tests() -> None:
    """Reset in-memory dispute store cleanly between test cases."""
    global _DISPUTE_MANAGER
    with _MANAGER_LOCK:
        _DISPUTE_MANAGER = DisputeCaseManager()


def _serialize_case(case: DisputeCase) -> DisputeCaseResponse:
    return DisputeCaseResponse.model_validate(asdict(case))


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[DisputeCaseResponse],
)
def open_dispute(
    payload: DisputeOpenRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_INVESTIGATE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[DisputeCaseResponse]:
    """Open a chargeback dispute against a captured payment in the database."""
    payment = db.scalar(
        select(Payment).where(Payment.payment_reference == payload.payment_reference)
    )
    if payment is None:
        raise NotFoundError(
            "Payment not found for dispute.",
            details={"payment_reference": payload.payment_reference},
        )
    if payment.status not in {PaymentStatus.CAPTURED.value, PaymentStatus.PARTIALLY_REFUNDED.value}:
        raise ConflictError(
            f"Cannot open dispute against payment in status '{payment.status}'.",
            details={"payment_reference": payment.payment_reference},
        )

    with _MANAGER_LOCK:
        case = _DISPUTE_MANAGER.open_dispute(
            payment_reference=payment.payment_reference,
            merchant_id=payment.merchant_id,
            customer_user_id=payment.customer_user_id,
            captured_amount=payment.captured_amount,
            disputed_amount=payload.disputed_amount,
            currency=Currency(payment.currency),
            reason_code=payload.reason_code,
        )
    return SuccessResponse(
        message="Dispute opened.",
        data=_serialize_case(case),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=SuccessResponse[list[DisputeCaseResponse]])
def list_disputes(
    request: Request,
    merchant_id: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[DisputeCaseResponse]]:
    """List disputes scoped cleanly to caller permissions and merchant ownership."""
    with _MANAGER_LOCK:
        cases = list(_DISPUTE_MANAGER._cases.values())

    if not (principal.roles & _PRIVILEGED_ROLES):
        if UserRole.MERCHANT.value in principal.roles:
            owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
            cases = [c for c in cases if c.merchant_id in owned_ids]
        else:
            cases = [c for c in cases if c.customer_user_id == principal.user.id]

    if merchant_id:
        cases = [c for c in cases if c.merchant_id == merchant_id]

    return SuccessResponse(
        message="Disputes retrieved.",
        data=[_serialize_case(c) for c in cases],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{dispute_reference}/evidence",
    response_model=SuccessResponse[DisputeCaseResponse],
)
def submit_dispute_evidence(
    dispute_reference: str,
    payload: DisputeEvidenceRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[DisputeCaseResponse]:
    """Attach representment evidence if caller is risk staff or the owning merchant."""
    with _MANAGER_LOCK:
        case = _DISPUTE_MANAGER._get_case(dispute_reference)
        is_privileged = PermissionCode.FRAUD_INVESTIGATE.value in principal.permissions
        if not is_privileged:
            owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
            if case.merchant_id not in owned_ids:
                raise AuthorizationError(
                    "Only the owning merchant or risk analyst can submit evidence."
                )

        updated = _DISPUTE_MANAGER.submit_evidence(
            dispute_reference=dispute_reference,
            evidence_type=payload.evidence_type,
            summary=payload.summary,
            submitted_by=principal.user.id,
        )
    return SuccessResponse(
        message="Dispute evidence submitted.",
        data=_serialize_case(updated),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/{dispute_reference}/resolve",
    response_model=SuccessResponse[DisputeCaseResponse],
)
def resolve_dispute(
    dispute_reference: str,
    payload: DisputeResolveRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_INVESTIGATE)),
) -> SuccessResponse[DisputeCaseResponse]:
    """Adjudicate an open dispute as won or lost."""
    with _MANAGER_LOCK:
        resolved = _DISPUTE_MANAGER.resolve_dispute(
            dispute_reference=dispute_reference,
            outcome=payload.outcome,
            notes=payload.notes,
        )
    return SuccessResponse(
        message=f"Dispute resolved as {resolved.status.value}.",
        data=_serialize_case(resolved),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/merchants/{merchant_id}/ratio",
    response_model=SuccessResponse[MerchantDisputeRatioResponse],
)
def get_merchant_dispute_ratio(
    merchant_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[MerchantDisputeRatioResponse]:
    """Compute live merchant dispute ratio against captured database payments."""
    if not (principal.roles & _PRIVILEGED_ROLES):
        owned_ids = {m.id for m in MerchantRepository(db).list_by_owner(principal.user.id)}
        if merchant_id not in owned_ids:
            raise AuthorizationError("Cannot inspect dispute ratio for another merchant.")

    captured_count = db.scalar(
        select(func.count(Payment.id)).where(
            Payment.merchant_id == merchant_id,
            Payment.status.in_(
                [PaymentStatus.CAPTURED.value, PaymentStatus.PARTIALLY_REFUNDED.value]
            ),
        )
    )
    with _MANAGER_LOCK:
        summary = _DISPUTE_MANAGER.compute_merchant_ratio(
            merchant_id=merchant_id,
            total_captured_payments=int(captured_count or 0),
        )
    return SuccessResponse(
        message="Merchant dispute ratio calculated.",
        data=MerchantDisputeRatioResponse.model_validate(asdict(summary)),
        request_id=getattr(request.state, "request_id", None),
    )
