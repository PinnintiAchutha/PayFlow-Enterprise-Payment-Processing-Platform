"""Payment initiation, capture, cancellation, and history REST endpoints."""

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import UserRole
from app.core.database import get_db
from app.payments.batch_processor import BatchPaymentProcessor
from app.payments.fx_engine import SimulatedFXRateEngine
from app.payments.service import PaymentService
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.payments import (
    BatchExecutionResponse,
    BatchPaymentCSVRequest,
    BatchRowOutcomeResponse,
    FXQuoteRequest,
    FXQuoteResponse,
    PaymentCancelRequest,
    PaymentCaptureRequest,
    PaymentInitiateRequest,
    PaymentResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/payments", tags=["Payment Processing"])

_PRIVILEGED_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[PaymentResponse],
)
def initiate_payment(
    payload: PaymentInitiateRequest,
    request: Request,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[PaymentResponse]:
    """Initiate and authorize (and optionally auto-capture) a simulated payment."""
    svc = PaymentService(db, settings=settings)
    payment, replayed = svc.initiate_payment(
        customer_user_id=principal.user.id,
        payload=payload,
        idempotency_key=idempotency_key,
        endpoint=str(request.url.path),
    )
    if replayed:
        response.headers["X-Idempotent-Replay"] = "true"
    return SuccessResponse(
        message="Payment replayed from idempotency cache." if replayed else "Payment processed.",
        data=payment,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=PaginatedResponse[PaymentResponse])
def list_payments(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    merchant_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    currency: str | None = Query(default=None),
    query: str | None = Query(default=None),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> PaginatedResponse[PaymentResponse]:
    """List payments scoped by caller role with pagination and search filters."""
    svc = PaymentService(db, settings=settings)
    pagination = PaginationParams(page=page, page_size=page_size)

    if principal.roles & _PRIVILEGED_ROLES:
        rows, total = svc.payments.search_payments(
            merchant_id=merchant_id,
            status=status_filter,
            currency=currency,
            query=query,
            offset=pagination.offset,
            limit=pagination.page_size,
        )
    elif UserRole.MERCHANT.value in principal.roles:
        owned_merchants = svc.merchants.list_by_owner(principal.user.id)
        owned_ids = {m.id for m in owned_merchants}
        target_merchant_id = merchant_id if merchant_id in owned_ids else None
        if merchant_id and merchant_id not in owned_ids:
            rows, total = [], 0
        elif target_merchant_id:
            rows, total = svc.payments.search_payments(
                merchant_id=target_merchant_id,
                status=status_filter,
                currency=currency,
                query=query,
                offset=pagination.offset,
                limit=pagination.page_size,
            )
        elif owned_ids:
            first_merchant_id = next(iter(owned_ids))
            rows, total = svc.payments.search_payments(
                merchant_id=first_merchant_id,
                status=status_filter,
                currency=currency,
                query=query,
                offset=pagination.offset,
                limit=pagination.page_size,
            )
        else:
            rows, total = [], 0
    else:
        rows, total = svc.payments.search_payments(
            customer_user_id=principal.user.id,
            merchant_id=merchant_id,
            status=status_filter,
            currency=currency,
            query=query,
            offset=pagination.offset,
            limit=pagination.page_size,
        )

    return PaginatedResponse(
        items=[PaymentResponse.model_validate(item) for item in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{payment_id}", response_model=SuccessResponse[PaymentResponse])
def get_payment(
    payment_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[PaymentResponse]:
    """Retrieve a single payment record."""
    payment = PaymentService(db, settings=settings).get_payment(
        payment_id,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Payment retrieved.",
        data=payment,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{payment_id}/capture", response_model=SuccessResponse[PaymentResponse])
def capture_payment(
    payment_id: str,
    payload: PaymentCaptureRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_CAPTURE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[PaymentResponse]:
    """Capture an authorized payment."""
    captured = PaymentService(db, settings=settings).capture_payment(
        payment_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Payment captured.",
        data=captured,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{payment_id}/cancel", response_model=SuccessResponse[PaymentResponse])
def cancel_payment(
    payment_id: str,
    payload: PaymentCancelRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_CANCEL)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[PaymentResponse]:
    """Cancel an initiated or uncaptured authorized payment."""
    cancelled = PaymentService(db, settings=settings).cancel_payment(
        payment_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Payment cancelled.",
        data=cancelled,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/batch",
    status_code=status.HTTP_200_OK,
    response_model=SuccessResponse[BatchExecutionResponse],
)
def process_payment_batch_csv(
    payload: BatchPaymentCSVRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
    db: Session = Depends(get_db),
) -> SuccessResponse[BatchExecutionResponse]:
    """Validate or execute a bulk CSV payment batch with row-level error isolation."""
    _ = principal
    report = BatchPaymentProcessor(db).process_csv(
        payload.raw_csv,
        dry_run=payload.dry_run,
        max_rows=payload.max_rows,
    )
    response_data = BatchExecutionResponse(
        batch_reference=report.batch_reference,
        dry_run=report.dry_run,
        total_rows=report.total_rows,
        valid_rows=report.valid_rows,
        succeeded_count=report.succeeded_count,
        failed_count=report.failed_count,
        total_accepted_amount=report.total_accepted_amount,
        row_outcomes=[
            BatchRowOutcomeResponse(
                row_number=row.row_number,
                succeeded=row.succeeded,
                payment_reference=row.payment_reference,
                amount=row.amount,
                error_message=row.error_message,
            )
            for row in report.row_outcomes
        ],
    )
    return SuccessResponse(
        message="Batch dry-run validated." if payload.dry_run else "Batch processed.",
        data=response_data,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/fx-quote", response_model=SuccessResponse[FXQuoteResponse])
def generate_fx_quote(
    payload: FXQuoteRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_READ)),
) -> SuccessResponse[FXQuoteResponse]:
    """Generate a Decimal-safe simulated FX conversion quote."""
    _ = principal
    quote = SimulatedFXRateEngine().quote_conversion(
        amount=payload.amount,
        source_currency=payload.source_currency,
        target_currency=payload.target_currency,
        spread_bps=payload.spread_bps,
    )
    return SuccessResponse(
        message="FX quote generated.",
        data=FXQuoteResponse(
            quote_reference=quote.quote_reference,
            source_currency=quote.source_currency,
            target_currency=quote.target_currency,
            source_amount=quote.source_amount,
            mid_rate=quote.mid_rate,
            applied_rate=quote.applied_rate,
            spread_bps=quote.spread_bps,
            gross_converted_amount=quote.gross_converted_amount,
            fx_fee_target_amount=quote.fx_fee_target_amount,
            net_converted_amount=quote.net_converted_amount,
            expires_at=quote.expires_at,
        ),
        request_id=getattr(request.state, "request_id", None),
    )
