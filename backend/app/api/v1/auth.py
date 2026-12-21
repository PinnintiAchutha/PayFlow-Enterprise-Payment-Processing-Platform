"""Authentication, verification, session, and RBAC REST endpoints."""

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.repositories.auth import UserSessionRepository
from app.schemas.auth import (
    AssignRoleRequest,
    AuthenticatedUserResponse,
    ChangePasswordRequest,
    LoginRequest,
    RefreshTokenRequest,
    RegisterRequest,
    TokenPairResponse,
    UserSessionResponse,
    VerifyAccountRequest,
)
from app.schemas.common import SuccessResponse
from app.security.dependencies import (
    AuthPrincipal,
    get_current_principal,
    require_permissions,
)
from app.security.rbac import PermissionCode
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["Authentication & RBAC"])


def _client_meta(request: Request) -> tuple[str | None, str | None]:
    ip_addr = request.client.host if request.client else None
    ua = request.headers.get("User-Agent")
    return ip_addr, ua


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[TokenPairResponse],
)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[TokenPairResponse]:
    """Register a new customer or merchant account."""
    ip_addr, ua = _client_meta(request)
    svc = AuthService(db, settings=settings)
    _, tokens = svc.register_user(payload, ip_address=ip_addr, user_agent=ua)
    return SuccessResponse(
        message="Account registered successfully.",
        data=tokens,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/login", response_model=SuccessResponse[TokenPairResponse])
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[TokenPairResponse]:
    """Authenticate credentials and issue access and refresh JWTs."""
    ip_addr, ua = _client_meta(request)
    svc = AuthService(db, settings=settings)
    _, tokens = svc.login(payload, ip_address=ip_addr, user_agent=ua)
    return SuccessResponse(
        message="Login successful.",
        data=tokens,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/refresh", response_model=SuccessResponse[TokenPairResponse])
def refresh_tokens(
    payload: RefreshTokenRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[TokenPairResponse]:
    """Rotate a refresh token for a fresh access/refresh token pair."""
    svc = AuthService(db, settings=settings)
    tokens = svc.refresh_session(payload.refresh_token)
    return SuccessResponse(
        message="Session refreshed.",
        data=tokens,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/verify", response_model=SuccessResponse[AuthenticatedUserResponse])
def verify_account(
    payload: VerifyAccountRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AuthenticatedUserResponse]:
    """Verify a user account using a signed verification token."""
    svc = AuthService(db, settings=settings)
    user = svc.verify_account(payload.verification_token)
    return SuccessResponse(
        message="Account verified successfully.",
        data=svc.to_user_response(user),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/logout", response_model=SuccessResponse[dict[str, str]])
def logout(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[dict[str, str]]:
    """Revoke the caller's active login session."""
    svc = AuthService(db, settings=settings)
    svc.logout(principal.session_id, principal.user.id)
    return SuccessResponse(
        message="Logged out successfully.",
        data={"session_id": principal.session_id, "status": "revoked"},
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/me", response_model=SuccessResponse[AuthenticatedUserResponse])
def get_me(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AuthenticatedUserResponse]:
    """Return the authenticated user's profile, roles, and permissions."""
    svc = AuthService(db, settings=settings)
    return SuccessResponse(
        message="Authenticated user profile retrieved.",
        data=svc.to_user_response(principal.user),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/sessions", response_model=SuccessResponse[list[UserSessionResponse]])
def list_my_sessions(
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
) -> SuccessResponse[list[UserSessionResponse]]:
    """List login sessions associated with the authenticated user."""
    sessions = UserSessionRepository(db).list_for_user(principal.user.id)
    data = [UserSessionResponse.model_validate(item) for item in sessions]
    return SuccessResponse(
        message="User sessions retrieved.",
        data=data,
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/change-password", response_model=SuccessResponse[dict[str, str]])
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    principal: AuthPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[dict[str, str]]:
    """Rotate user password and revoke active sessions."""
    svc = AuthService(db, settings=settings)
    svc.change_password(principal.user, payload)
    return SuccessResponse(
        message="Password updated successfully. Please log in again.",
        data={"status": "password_updated"},
        request_id=getattr(request.state, "request_id", None),
    )


@router.post("/users/{user_id}/roles", response_model=SuccessResponse[AuthenticatedUserResponse])
def assign_user_role(
    user_id: str,
    payload: AssignRoleRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.USERS_WRITE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SuccessResponse[AuthenticatedUserResponse]:
    """Assign an RBAC role to a target user (requires users:write)."""
    svc = AuthService(db, settings=settings)
    updated_user = svc.assign_role(
        target_user_id=user_id,
        role_name=payload.role_name,
        actor_id=principal.user.id,
    )
    return SuccessResponse(
        message="Role assigned successfully.",
        data=svc.to_user_response(updated_user),
        request_id=getattr(request.state, "request_id", None),
    )
