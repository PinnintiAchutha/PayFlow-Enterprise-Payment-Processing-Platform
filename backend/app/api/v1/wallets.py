"""Virtual wallet management, balance operations, transfers, and statement REST endpoints."""

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.core.database import get_db
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.wallets import (
    WalletCreateRequest,
    WalletLimitsUpdateRequest,
    WalletOperationRequest,
    WalletResponse,
    WalletStatementResponse,
    WalletStatusUpdateRequest,
    WalletTransactionResponse,
    WalletTransferRequest,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode
from app.wallets.service import WalletService

router = APIRouter(prefix="/wallets", tags=["Wallet Management"])

_PRIVILEGED_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.AUDITOR.value,
    }
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[WalletResponse],
)
def create_wallet(
    payload: WalletCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletResponse]:
    """Create a simulated virtual wallet."""
    wallet = WalletService(db).create_wallet(
        owner_user_id=principal.user.id,
        actor_roles=principal.roles,
        payload=payload,
    )
    return SuccessResponse(
        message="Virtual wallet created.",
        data=wallet,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=PaginatedResponse[WalletResponse])
def list_wallets(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[WalletResponse]:
    """List wallets owned by the caller (or all wallets for privileged staff)."""
    svc = WalletService(db)
    pagination = PaginationParams(page=page, page_size=page_size)
    if principal.roles & _PRIVILEGED_ROLES:
        rows, total = svc.wallets.list_paginated(
            offset=pagination.offset, limit=pagination.page_size
        )
    else:
        owned = svc.wallets.list_for_owner(principal.user.id)
        total = len(owned)
        rows = owned[pagination.offset : pagination.offset + pagination.page_size]

    return PaginatedResponse(
        items=[WalletResponse.model_validate(w) for w in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/transfer", response_model=SuccessResponse[dict[str, WalletTransactionResponse]])
def transfer_funds(
    payload: WalletTransferRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_TRANSACT)),
    db: Session = Depends(get_db),
) -> SuccessResponse[dict[str, WalletTransactionResponse]]:
    """Atomically transfer funds between two virtual wallets of the same currency."""
    debit_tx, credit_tx = WalletService(db).transfer(
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Wallet transfer completed.",
        data={"debit": debit_tx, "credit": credit_tx},
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{wallet_id}", response_model=SuccessResponse[WalletResponse])
def get_wallet(
    wallet_id: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletResponse]:
    """Retrieve wallet balance and configuration."""
    svc = WalletService(db)
    wallet = svc.wallets.get_or_404(wallet_id, resource_name="Wallet")
    svc._assert_wallet_access(wallet, principal.user.id, principal.roles, write=False)
    return SuccessResponse(
        message="Wallet retrieved.",
        data=WalletResponse.model_validate(wallet),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{wallet_id}/credit", response_model=SuccessResponse[WalletTransactionResponse])
def credit_wallet(
    wallet_id: str,
    payload: WalletOperationRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_TRANSACT)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletTransactionResponse]:
    """Credit simulated funds into a virtual wallet."""
    tx = WalletService(db).credit_wallet(
        wallet_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Wallet credited.",
        data=tx,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/{wallet_id}/debit", response_model=SuccessResponse[WalletTransactionResponse])
def debit_wallet(
    wallet_id: str,
    payload: WalletOperationRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_TRANSACT)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletTransactionResponse]:
    """Debit funds from a virtual wallet with double-spending and limit checks."""
    tx = WalletService(db).debit_wallet(
        wallet_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Wallet debited.",
        data=tx,
        request_id=getattr(request.state, "request_id", None),
    )


@router.get(
    "/{wallet_id}/transactions",
    response_model=PaginatedResponse[WalletTransactionResponse],
)
def list_wallet_transactions(
    wallet_id: str,
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[WalletTransactionResponse]:
    """Paginate immutable movement log for a wallet."""
    svc = WalletService(db)
    wallet = svc.wallets.get_or_404(wallet_id, resource_name="Wallet")
    svc._assert_wallet_access(wallet, principal.user.id, principal.roles, write=False)

    pagination = PaginationParams(page=page, page_size=page_size)
    rows, total = svc.wallet_txs.list_for_wallet(
        wallet.id, offset=pagination.offset, limit=pagination.page_size
    )
    return PaginatedResponse(
        items=[WalletTransactionResponse.model_validate(r) for r in rows],
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/{wallet_id}/statement", response_model=SuccessResponse[WalletStatementResponse])
def get_wallet_statement(
    wallet_id: str,
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_READ)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletStatementResponse]:
    """Generate a periodic statement for a virtual wallet."""
    stmt = WalletService(db).generate_statement(
        wallet_id,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
        days=days,
    )
    return SuccessResponse(
        message="Wallet statement generated.",
        data=stmt,
        request_id=getattr(request.state, "request_id", None),
    )


@router.patch("/{wallet_id}/limits", response_model=SuccessResponse[WalletResponse])
def update_wallet_limits(
    wallet_id: str,
    payload: WalletLimitsUpdateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_TRANSACT)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletResponse]:
    """Update daily and monthly spending limits on a wallet."""
    updated = WalletService(db).update_limits(
        wallet_id,
        payload,
        actor_id=principal.user.id,
        actor_roles=principal.roles,
    )
    return SuccessResponse(
        message="Wallet limits updated.",
        data=updated,
        request_id=getattr(request.state, "request_id", None),
    )


@router.patch("/{wallet_id}/status", response_model=SuccessResponse[WalletResponse])
def update_wallet_status(
    wallet_id: str,
    payload: WalletStatusUpdateRequest,
    request: Request,
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.WALLETS_MANAGE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[WalletResponse]:
    """Freeze, activate, or close a virtual wallet (requires wallets:manage)."""
    updated = WalletService(db).update_status(wallet_id, payload)
    return SuccessResponse(
        message="Wallet status updated.",
        data=updated,
        request_id=getattr(request.state, "request_id", None),
    )
