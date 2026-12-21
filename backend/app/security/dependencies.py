"""FastAPI security dependencies for JWT verification, session checks, and RBAC."""

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.constants import UserRole
from app.core.database import get_db
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.logging import set_request_context
from app.models.auth import User
from app.repositories.auth import UserRepository, UserSessionRepository
from app.security.jwt import decode_token
from app.security.rbac import PermissionCode, resolve_permissions_for_roles

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class AuthPrincipal:
    """Resolved authenticated caller attached to protected FastAPI requests."""

    user: User
    session_id: str
    roles: frozenset[str]
    permissions: frozenset[str]

    def has_permission(self, permission: PermissionCode | str) -> bool:
        """Return True if principal possesses the given permission."""
        code = permission.value if isinstance(permission, PermissionCode) else permission
        return code in self.permissions

    def has_role(self, role: UserRole | str) -> bool:
        """Return True if principal holds the given role."""
        name = role.value if isinstance(role, UserRole) else role
        return name in self.roles


def get_current_principal(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthPrincipal:
    """Authenticate Bearer JWT, confirm active session and user, and resolve RBAC."""
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Missing Bearer authentication token.")

    claims = decode_token(credentials.credentials, expected_type="access", settings=settings)
    if not claims.session_id:
        raise AuthenticationError("Access token missing session identifier.")

    session_repo = UserSessionRepository(db)
    active_session = session_repo.get_active_by_id(claims.session_id)
    if active_session is None:
        raise AuthenticationError("Session has expired or been logged out.")

    user = UserRepository(db).get_with_roles(claims.sub)
    if user is None or not user.is_active:
        raise AuthenticationError("User account not found or deactivated.")

    roles = sorted({assignment.role.name for assignment in user.role_assignments})
    permissions = resolve_permissions_for_roles(roles)

    set_request_context(user_id=user.id)
    request.state.user_id = user.id
    return AuthPrincipal(
        user=user,
        session_id=active_session.id,
        roles=frozenset(roles),
        permissions=frozenset(permissions),
    )


def get_current_user(principal: AuthPrincipal = Depends(get_current_principal)) -> User:
    """Convenience dependency returning the authenticated User ORM model."""
    return principal.user


def require_permissions(*required: PermissionCode | str) -> Callable[..., AuthPrincipal]:
    """Dependency factory enforcing that the caller holds all specified permissions."""

    def _dependency(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
        missing = [
            perm.value if isinstance(perm, PermissionCode) else perm
            for perm in required
            if not principal.has_permission(perm)
        ]
        if missing:
            raise AuthorizationError(
                "Insufficient permissions for this operation.",
                details={"missing_permissions": missing},
            )
        return principal

    return _dependency


def require_roles(*allowed_roles: UserRole | str) -> Callable[..., AuthPrincipal]:
    """Dependency factory enforcing that the caller holds at least one allowed role."""

    allowed_names = {r.value if isinstance(r, UserRole) else r for r in allowed_roles}

    def _dependency(principal: AuthPrincipal = Depends(get_current_principal)) -> AuthPrincipal:
        if not (principal.roles & allowed_names):
            raise AuthorizationError(
                "Role is not authorized for this resource.",
                details={"allowed_roles": sorted(allowed_names)},
            )
        return principal

    return _dependency
