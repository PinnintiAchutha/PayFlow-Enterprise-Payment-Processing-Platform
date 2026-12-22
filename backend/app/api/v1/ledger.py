"""Double-entry accounting ledger, journal posting, and trial balance endpoints."""

from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.constants import Currency
from app.core.database import get_db
from app.ledger.invariants import AccountingInvariantVerifier
from app.ledger.statements import FinancialStatementGenerator
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.ledger import (
    BalanceSheetResponse,
    IncomeStatementResponse,
    InvariantCheckResponse,
    JournalPostRequest,
    LedgerAccountCreateRequest,
    LedgerAccountResponse,
    LedgerEntryResponse,
    TrialBalanceResponse,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.services.ledger_service import LedgerService

router = APIRouter(prefix="/ledger", tags=["Ledger & Accounting"])


@router.get("/accounts", response_model=SuccessResponse[list[LedgerAccountResponse]])
def list_ledger_accounts(
    request: Request,
    currency: Currency | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[LedgerAccountResponse]]:
    """List chart of accounts entries optionally filtered by currency."""
    svc = LedgerService(db)
    svc.ensure_system_accounts(currency or Currency.USD)
    db.commit()
    accounts = svc.accounts.list_by_currency(currency.value if currency else None)
    return SuccessResponse(
        message="Ledger accounts retrieved.",
        data=[LedgerAccountResponse.model_validate(a) for a in accounts],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/accounts",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[LedgerAccountResponse],
)
def create_ledger_account(
    payload: LedgerAccountCreateRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_ADJUST)),
    db: Session = Depends(get_db),
) -> SuccessResponse[LedgerAccountResponse]:
    """Create a custom chart-of-accounts ledger account (requires ledger:adjust)."""
    created = LedgerService(db).create_account(payload)
    return SuccessResponse(
        message="Ledger account created.",
        data=created,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/entries", response_model=PaginatedResponse[LedgerEntryResponse])
def list_ledger_entries(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
    account_id: str | None = Query(default=None),
    journal_batch_id: str | None = Query(default=None),
    reference_type: str | None = Query(default=None),
    reference_id: str | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[LedgerEntryResponse]:
    """List immutable double-entry ledger lines."""
    pagination = PaginationParams(page=page, page_size=page_size)
    rows, total = LedgerService(db).entries.list_entries(
        account_id=account_id,
        journal_batch_id=journal_batch_id,
        reference_type=reference_type,
        reference_id=reference_id,
        offset=pagination.offset,
        limit=pagination.page_size,
    )
    return PaginatedResponse(
        items=[LedgerEntryResponse.model_validate(r) for r in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/journals",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[list[LedgerEntryResponse]],
)
def post_manual_journal(
    payload: JournalPostRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_ADJUST)),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[LedgerEntryResponse]]:
    """Post a balanced multi-line double-entry journal (requires ledger:adjust)."""
    entries = LedgerService(db).post_journal(payload, commit=True)
    return SuccessResponse(
        message="Balanced journal batch posted.",
        data=entries,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/trial-balance", response_model=SuccessResponse[TrialBalanceResponse])
def get_trial_balance(
    request: Request,
    currency: Currency = Query(default=Currency.USD),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[TrialBalanceResponse]:
    """Compute trial balance verifying debits equal credits."""
    tb = LedgerService(db).generate_trial_balance(currency)
    return SuccessResponse(
        message="Trial balance generated.",
        data=tb,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/statements/income-statement", response_model=SuccessResponse[IncomeStatementResponse])
def get_income_statement(
    request: Request,
    currency: Currency = Query(default=Currency.USD),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[IncomeStatementResponse]:
    """Generate GAAP-aligned profit and loss statement for a reporting currency."""
    report = FinancialStatementGenerator(db).generate_income_statement(currency)
    return SuccessResponse(
        message="Income statement generated.",
        data=IncomeStatementResponse.model_validate(asdict(report)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/statements/balance-sheet", response_model=SuccessResponse[BalanceSheetResponse])
def get_balance_sheet(
    request: Request,
    currency: Currency = Query(default=Currency.USD),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[BalanceSheetResponse]:
    """Generate double-entry Balance Sheet verifying Assets == Liabilities + Equity."""
    report = FinancialStatementGenerator(db).generate_balance_sheet(currency)
    return SuccessResponse(
        message="Balance sheet generated.",
        data=BalanceSheetResponse.model_validate(asdict(report)),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/statements/verify-invariants",
    response_model=SuccessResponse[InvariantCheckResponse],
)
def verify_accounting_invariants(
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.LEDGER_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[InvariantCheckResponse]:
    """Verify ledger journal parity, account balance replay, and wallet chain integrity."""
    report = AccountingInvariantVerifier(db).verify_all()
    payload = InvariantCheckResponse(
        checked_journal_batches=report.checked_journal_batches,
        checked_ledger_accounts=report.checked_ledger_accounts,
        checked_wallets=report.checked_wallets,
        all_passed=report.all_passed,
        violations=report.violations,
    )
    return SuccessResponse(
        message="Accounting invariant verification completed.",
        data=payload,
        request_id=getattr(request.state, "request_id", None),
    )
