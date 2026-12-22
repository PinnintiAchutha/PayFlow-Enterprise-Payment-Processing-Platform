"""User profile, customer preferences, and administrative user management endpoints."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.schemas.auth import AuthenticatedUserResponse
from app.schemas.common import PaginatedResponse, PaginationMeta, PaginationParams, SuccessResponse
from app.schemas.users_merchants import (
    AdminUserStatusUpdateRequest,
    CustomerProfileResponse,
    CustomerProfileUpdateRequest,
    UserProfileUpdateRequest,
)
from app.security.dependencies import AuthPrincipal, get_current_principal, require_permissions
from app.security.rbac import PermissionCode
from app.services.auth_service import AuthService
from app.services.user_service import UserProfileService

router = APIRouter(prefix="/users", tags=["Users & Customer Profiles"])


@router.patch("/profile", response_model=SuccessResponse[AuthenticatedUserResponse])
def update_my_profile(
    payload: UserProfileUpdateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> SuccessResponse[AuthenticatedUserResponse]:
    """Update the authenticated user's profile fields."""
    svc = UserProfileService(db)
    updated = svc.update_own_profile(principal.user, payload)
    auth_svc = AuthService(db)
    return SuccessResponse(
        message="User profile updated.",
        data=auth_svc.to_user_response(updated),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/customer", response_model=SuccessResponse[CustomerProfileResponse])
def get_my_customer_profile(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> SuccessResponse[CustomerProfileResponse]:
    """Retrieve (or auto-provision) the caller's customer profile."""
    customer = UserProfileService(db).get_or_create_customer_profile(principal.user)
    return SuccessResponse(
        message="Customer profile retrieved.",
        data=CustomerProfileResponse.model_validate(customer),
        request_id=getattr(request.state, "request_id", None),
    )


@router.patch("/customer", response_model=SuccessResponse[CustomerProfileResponse])
def update_my_customer_profile(
    payload: CustomerProfileUpdateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> SuccessResponse[CustomerProfileResponse]:
    """Update the caller's customer billing preferences."""
    customer = UserProfileService(db).update_customer_profile(principal.user, payload)
    return SuccessResponse(
        message="Customer profile updated.",
        data=CustomerProfileResponse.model_validate(customer),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("", response_model=PaginatedResponse[AuthenticatedUserResponse])
def list_users(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=120),
    is_active: bool | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.USERS_READ)),
    db: Session = Depends(get_db),
) -> PaginatedResponse[AuthenticatedUserResponse]:
    """Paginated listing of platform users (requires users:read)."""
    pagination = PaginationParams(page=page, page_size=page_size)
    users, total = UserProfileService(db).list_users(
        search=search,
        is_active=is_active,
        offset=pagination.offset,
        limit=pagination.page_size,
    )
    auth_svc = AuthService(db)
    items = [auth_svc.to_user_response(u) for u in users]
    return PaginatedResponse(
        items=items,
        meta=PaginationMeta.build(
            page=pagination.page,
            page_size=pagination.page_size,
            total_items=total,
        ),
        request_id=getattr(request.state, "request_id", None),
    )


@router.patch("/{user_id}/status", response_model=SuccessResponse[AuthenticatedUserResponse])
def update_user_status(
    user_id: str,
    payload: AdminUserStatusUpdateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.USERS_WRITE)),
    db: Session = Depends(get_db),
) -> SuccessResponse[AuthenticatedUserResponse]:
    """Activate or deactivate a user account (requires users:write)."""
    updated = UserProfileService(db).set_user_active_status(
        target_user_id=user_id,
        is_active=payload.is_active,
        actor_id=principal.user.id,
    )
    return SuccessResponse(
        message="User account status updated.",
        data=AuthService(db).to_user_response(updated),
        request_id=getattr(request.state, "request_id", None),
    )
