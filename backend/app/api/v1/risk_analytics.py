"""REST APIs for settlement aging, chargeback monitoring, underwriting & wallet FX."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.analytics.settlement_aging import SettlementAgingEngine, UnsettledReceivableItem
from app.core.database import get_db
from app.fraud.chargeback_analytics import ChargebackEventSample, ChargebackMonitoringEngine
from app.merchants.tier_underwriting import MerchantUnderwritingEngine, MerchantUnderwritingInput
from app.schemas.common import SuccessResponse
from app.schemas.risk_analytics import (
    ChargebackMonitoringRequest,
    ChargebackMonitoringResponse,
    MerchantUnderwritingRequest,
    MerchantUnderwritingResponse,
    SettlementAgingRequest,
    SettlementAgingResponse,
    WalletFXConversionReceiptResponse,
    WalletFXExecuteRequest,
    WalletFXQuoteLockRequest,
    WalletFXQuoteLockResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.wallets.multi_currency_converter import WalletMultiCurrencyConverter

router = APIRouter(tags=["Risk Analytics & Multi-Currency Wallets"])

_wallet_fx_converter = WalletMultiCurrencyConverter()


def reset_risk_analytics_state() -> None:
    """Reset in-memory locked FX quote registry cleanly between tests."""
    global _wallet_fx_converter
    _wallet_fx_converter = WalletMultiCurrencyConverter()


@router.post(
    "/analytics/settlement-aging",
    response_model=SuccessResponse[SettlementAgingResponse],
)
def compute_settlement_aging(
    payload: SettlementAgingRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.REPORTS_READ)),
) -> SuccessResponse[SettlementAgingResponse]:
    """Compute receivable aging buckets, overdue totals, and weighted DSO exposure."""
    items = [
        UnsettledReceivableItem(
            reference_id=it.reference_id,
            merchant_id=it.merchant_id,
            currency=payload.currency,
            amount=it.amount,
            captured_date=it.captured_date,
            expected_release_date=it.expected_release_date,
            is_disputed=it.is_disputed,
        )
        for it in payload.items
    ]
    report = SettlementAgingEngine.analyze_receivables(
        items,
        currency=payload.currency,
        as_of=payload.as_of,
        sla_cutoff_days=payload.sla_cutoff_days,
    )
    return SuccessResponse(
        message="Settlement aging analysis completed.",
        data=SettlementAgingResponse.model_validate(asdict(report)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/fraud/chargeback-monitoring",
    response_model=SuccessResponse[ChargebackMonitoringResponse],
)
def evaluate_chargeback_monitoring(
    payload: ChargebackMonitoringRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.FRAUD_READ)),
) -> SuccessResponse[ChargebackMonitoringResponse]:
    """Evaluate merchant dispute ratio bps against Visa/Mastercard monitoring tiers."""
    events = [
        ChargebackEventSample(
            dispute_reference=d.dispute_reference,
            merchant_id=payload.merchant_id,
            reason_code=d.reason_code,
            amount=d.amount,
            currency=payload.currency,
            is_fraud_coded=d.is_fraud_coded,
        )
        for d in payload.disputes
    ]
    report = ChargebackMonitoringEngine.evaluate_merchant_month(
        merchant_id=payload.merchant_id,
        total_sales_count=payload.total_sales_count,
        total_sales_volume=payload.total_sales_volume,
        disputes=events,
        currency=payload.currency,
    )
    return SuccessResponse(
        message="Chargeback monitoring assessment completed.",
        data=ChargebackMonitoringResponse.model_validate(asdict(report)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/merchants/underwriting-score",
    response_model=SuccessResponse[MerchantUnderwritingResponse],
)
def score_merchant_underwriting(
    payload: MerchantUnderwritingRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.MERCHANTS_VERIFY)),
) -> SuccessResponse[MerchantUnderwritingResponse]:
    """Score merchant risk profile returning reserve ratio and settlement delay policy."""
    result = MerchantUnderwritingEngine.evaluate(
        MerchantUnderwritingInput(
            merchant_id=payload.merchant_id,
            mcc_code=payload.mcc_code,
            country_code=payload.country_code,
            months_in_operation=payload.months_in_operation,
            projected_monthly_volume=payload.projected_monthly_volume,
            average_ticket_amount=payload.average_ticket_amount,
            prior_chargeback_bps=payload.prior_chargeback_bps,
            kyc_documents_verified=payload.kyc_documents_verified,
            beneficial_owner_verified=payload.beneficial_owner_verified,
            currency=payload.currency,
        )
    )
    return SuccessResponse(
        message="Merchant underwriting evaluation completed.",
        data=MerchantUnderwritingResponse.model_validate(asdict(result)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/wallets/fx-quote-lock",
    response_model=SuccessResponse[WalletFXQuoteLockResponse],
    status_code=status.HTTP_201_CREATED,
)
def lock_wallet_fx_quote(
    payload: WalletFXQuoteLockRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_TRANSACT)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletFXQuoteLockResponse]:
    """Create a locked FX conversion quote between two user-owned virtual wallets."""
    locked = _wallet_fx_converter.create_quote_lock(
        db,
        owner_user_id=principal.user.id,
        source_wallet_id=payload.source_wallet_id,
        target_wallet_id=payload.target_wallet_id,
        source_amount=payload.source_amount,
        spread_bps=payload.spread_bps,
        min_target_amount=payload.min_target_amount,
    )
    resp = WalletFXQuoteLockResponse(
        quote_reference=locked.quote_reference,
        source_wallet_id=locked.source_wallet_id,
        target_wallet_id=locked.target_wallet_id,
        source_currency=locked.quote.source_currency.value,
        target_currency=locked.quote.target_currency.value,
        source_amount=locked.quote.source_amount,
        applied_rate=locked.quote.applied_rate,
        fx_fee_target_amount=locked.quote.fx_fee_target_amount,
        net_converted_amount=locked.quote.net_converted_amount,
        min_target_amount=locked.min_target_amount,
        expires_at=locked.quote.expires_at,
    )
    return SuccessResponse(
        message="Wallet FX quote locked.",
        data=resp,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/wallets/fx-quote-execute",
    response_model=SuccessResponse[WalletFXConversionReceiptResponse],
)
def execute_wallet_fx_quote(
    payload: WalletFXExecuteRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_TRANSACT)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletFXConversionReceiptResponse]:
    """Execute a locked cross-currency wallet FX conversion atomically."""
    receipt = _wallet_fx_converter.execute_locked_quote(
        db,
        quote_reference=payload.quote_reference,
        actor_user_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Cross-currency wallet conversion executed.",
        data=WalletFXConversionReceiptResponse.model_validate(asdict(receipt)),
        request_id=getattr(request.state, "request_id", None),
    )
