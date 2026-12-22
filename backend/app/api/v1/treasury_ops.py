"""REST endpoints for fiscal period close, treasury sweeps, BAI2/MT940, and checkout 3DS2."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Request, status

from app.ledger.period_close import AccountingPeriod, AccountingPeriodCloseEngine, PeriodStatus
from app.payments.checkout_session import (
    CheckoutLineItem,
    CheckoutSession,
    CheckoutSessionEngine,
)
from app.reconciliation.statement_parser import BankStatementParser
from app.schemas.common import SuccessResponse
from app.schemas.treasury_ops import (
    AccountingPeriodResponse,
    CheckoutCompleteRequest,
    CheckoutSessionCreateRequest,
    CheckoutSessionResponse,
    CheckoutThreeDSStartRequest,
    CheckoutThreeDSVerifyRequest,
    PeriodOpenRequest,
    PeriodTransitionRequest,
    StatementParseRequest,
    StatementParseResponse,
    TreasurySweepRequest,
    TreasurySweepResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.settlements.treasury_sweep import TreasuryPoolAccount, TreasurySweepAutopilot

router = APIRouter(tags=["Treasury & Checkout Operations"])

_period_engine = AccountingPeriodCloseEngine()
_checkout_engine = CheckoutSessionEngine()


def reset_treasury_ops_state() -> None:
    """Reset singleton engines cleanly during isolated test runs."""
    global _period_engine, _checkout_engine
    _period_engine = AccountingPeriodCloseEngine()
    _checkout_engine = CheckoutSessionEngine()


def _serialize_period(period: AccountingPeriod) -> AccountingPeriodResponse:
    return AccountingPeriodResponse(
        period_code=period.period_code,
        start_date=period.start_date,
        end_date=period.end_date,
        status=period.status.value,
        checklist_completed=dict(period.checklist_completed),
        certification_hash=period.certification_hash,
        closed_by=period.closed_by,
        closed_at=period.closed_at,
    )


def _serialize_checkout(sess: CheckoutSession) -> CheckoutSessionResponse:
    return CheckoutSessionResponse(
        session_reference=sess.session_reference,
        merchant_id=sess.merchant_id,
        customer_user_id=sess.customer_user_id,
        currency=sess.currency.value,
        subtotal_amount=sess.subtotal_amount,
        tax_amount=sess.tax_amount,
        shipping_amount=sess.shipping_amount,
        total_amount=sess.total_amount,
        status=sess.status.value,
        require_3ds=sess.require_3ds,
        created_at=sess.created_at,
        expires_at=sess.expires_at,
        payment_reference=sess.payment_reference,
        acs_transaction_id=sess.challenge.acs_transaction_id if sess.challenge else None,
        challenge_status=sess.challenge.status if sess.challenge else None,
    )


@router.post(
    "/ledger/periods",
    response_model=SuccessResponse[AccountingPeriodResponse],
    status_code=status.HTTP_201_CREATED,
)
def open_accounting_period(
    payload: PeriodOpenRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_ADJUST)),
) -> SuccessResponse[AccountingPeriodResponse]:
    """Register a new fiscal accounting period with mandatory close checklist."""
    period = _period_engine.open_period(
        period_code=payload.period_code,
        start_date=payload.start_date,
        end_date=payload.end_date,
    )
    return SuccessResponse(
        message="Fiscal accounting period opened.",
        data=_serialize_period(period),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/ledger/periods/{period_code}",
    response_model=SuccessResponse[AccountingPeriodResponse],
)
def get_accounting_period(
    period_code: str,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
) -> SuccessResponse[AccountingPeriodResponse]:
    """Inspect a fiscal accounting period and its close checklist status."""
    period = _period_engine.get_period(period_code)
    return SuccessResponse(
        message="Fiscal accounting period retrieved.",
        data=_serialize_period(period),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/ledger/periods/{period_code}/tasks/{task_name}",
    response_model=SuccessResponse[AccountingPeriodResponse],
)
def complete_period_close_task(
    period_code: str,
    task_name: str,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_ADJUST)),
) -> SuccessResponse[AccountingPeriodResponse]:
    """Mark one mandatory GAAP close checklist task complete."""
    period = _period_engine.mark_task_complete(period_code, task_name)
    return SuccessResponse(
        message=f"Period checklist task '{task_name}' completed.",
        data=_serialize_period(period),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/ledger/periods/{period_code}/transition",
    response_model=SuccessResponse[AccountingPeriodResponse],
)
def transition_accounting_period(
    period_code: str,
    payload: PeriodTransitionRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_ADJUST)),
) -> SuccessResponse[AccountingPeriodResponse]:
    """Transition an accounting period to soft_closed or immutable hard_locked state."""
    period = _period_engine.transition_status(
        period_code,
        target_status=PeriodStatus(payload.target_status),
        actor_id=principal.user.id,
        trial_balance_digest=payload.trial_balance_digest,
    )
    return SuccessResponse(
        message=f"Accounting period transitioned to {period.status.value}.",
        data=_serialize_period(period),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/settlements/treasury-sweep",
    response_model=SuccessResponse[TreasurySweepResponse],
)
def run_treasury_sweep(
    payload: TreasurySweepRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.SETTLEMENTS_EXECUTE)),
) -> SuccessResponse[TreasurySweepResponse]:
    """Run automated hub-and-spoke zero-balance treasury liquidity rebalancing."""
    pools = [
        TreasuryPoolAccount(
            account_code=p.account_code,
            currency=payload.currency,
            current_balance=p.current_balance,
            target_minimum_balance=p.target_minimum_balance,
            target_maximum_balance=p.target_maximum_balance,
            is_hub=p.is_hub,
        )
        for p in payload.pools
    ]
    report = TreasurySweepAutopilot.run_rebalance(pools, currency=payload.currency)
    return SuccessResponse(
        message="Treasury liquidity sweep rebalance completed.",
        data=TreasurySweepResponse.model_validate(asdict(report)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/reconciliation/statements/parse",
    response_model=SuccessResponse[StatementParseResponse],
)
def parse_bank_statement(
    payload: StatementParseRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.RECONCILIATION_RESOLVE)),
) -> SuccessResponse[StatementParseResponse]:
    """Parse simulated BAI2 or SWIFT MT940 bank statements with balance continuity check."""
    if payload.statement_format == "bai2":
        parsed = BankStatementParser.parse_bai2(payload.raw_content)
    else:
        parsed = BankStatementParser.parse_mt940(payload.raw_content)
    return SuccessResponse(
        message=f"{parsed.format_name} bank statement parsed cleanly.",
        data=StatementParseResponse.model_validate(asdict(parsed)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/payments/checkout-sessions",
    response_model=SuccessResponse[CheckoutSessionResponse],
    status_code=status.HTTP_201_CREATED,
)
def create_checkout_session(
    payload: CheckoutSessionCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
) -> SuccessResponse[CheckoutSessionResponse]:
    """Create a hosted checkout session enforcing strict Decimal basket totals."""
    items = [
        CheckoutLineItem(
            sku=item.sku,
            description=item.description,
            quantity=item.quantity,
            unit_price=item.unit_price,
        )
        for item in payload.line_items
    ]
    sess = _checkout_engine.create_session(
        merchant_id=payload.merchant_id,
        currency=payload.currency,
        line_items=items,
        tax_amount=payload.tax_amount,
        shipping_amount=payload.shipping_amount,
        customer_user_id=principal.user.id,
        ttl_minutes=payload.ttl_minutes,
        three_ds_threshold=payload.three_ds_threshold,
        idempotency_key=payload.idempotency_key,
    )
    return SuccessResponse(
        message="Checkout session created.",
        data=_serialize_checkout(sess),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/payments/checkout-sessions/{session_reference}/3ds/start",
    response_model=SuccessResponse[CheckoutSessionResponse],
)
def start_checkout_3ds(
    session_reference: str,
    payload: CheckoutThreeDSStartRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
) -> SuccessResponse[CheckoutSessionResponse]:
    """Initiate simulated EMV 3DS2 ACS challenge for a checkout session."""
    _checkout_engine.start_3ds_challenge(session_reference, simulated_otp=payload.simulated_otp)
    sess = _checkout_engine.get_session(session_reference)
    return SuccessResponse(
        message="Simulated 3DS2 challenge initiated.",
        data=_serialize_checkout(sess),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/payments/checkout-sessions/{session_reference}/3ds/verify",
    response_model=SuccessResponse[CheckoutSessionResponse],
)
def verify_checkout_3ds(
    session_reference: str,
    payload: CheckoutThreeDSVerifyRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
) -> SuccessResponse[CheckoutSessionResponse]:
    """Verify 3DS2 challenge OTP for an awaiting checkout session."""
    sess = _checkout_engine.verify_3ds_challenge(
        session_reference, submitted_otp=payload.submitted_otp
    )
    return SuccessResponse(
        message="Checkout session authenticated via simulated 3DS2.",
        data=_serialize_checkout(sess),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/payments/checkout-sessions/{session_reference}/complete",
    response_model=SuccessResponse[CheckoutSessionResponse],
)
def complete_checkout_session(
    session_reference: str,
    payload: CheckoutCompleteRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.PAYMENTS_INITIATE)),
) -> SuccessResponse[CheckoutSessionResponse]:
    """Complete a checkout session once authorization and 3DS2 requirements pass."""
    sess = _checkout_engine.complete_checkout(
        session_reference, payment_reference=payload.payment_reference
    )
    return SuccessResponse(
        message="Checkout session completed.",
        data=_serialize_checkout(sess),
        request_id=getattr(request.state, "request_id", None),
    )
