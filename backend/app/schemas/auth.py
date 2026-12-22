"""Pydantic schemas for authentication, session management, and RBAC."""

from datetime import datetime

from pydantic import EmailStr, Field

from app.core.constants import UserRole
from app.schemas.common import PayFlowBaseSchema


class RegisterRequest(PayFlowBaseSchema):
    """User registration request payload."""

    email: EmailStr
    username: str = Field(..., min_length=3, max_length=50, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(..., min_length=10, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=150)
    phone: str | None = Field(default=None, max_length=32)
    account_type: UserRole = Field(default=UserRole.CUSTOMER)


class LoginRequest(PayFlowBaseSchema):
    """Credentials payload for authentication."""

    email_or_username: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)


class RefreshTokenRequest(PayFlowBaseSchema):
    """Refresh token rotation request."""

    refresh_token: str = Field(..., min_length=20)


class VerifyAccountRequest(PayFlowBaseSchema):
    """Account email verification request."""

    verification_token: str = Field(..., min_length=20)


class ChangePasswordRequest(PayFlowBaseSchema):
    """Authenticated password rotation payload."""

    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=10, max_length=128)


class AssignRoleRequest(PayFlowBaseSchema):
    """Administrative role assignment payload."""

    role_name: UserRole


class TokenPairResponse(PayFlowBaseSchema):
    """Access and refresh JWT pair returned upon login or refresh."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    session_id: str
    verification_token: str | None = None


class AuthenticatedUserResponse(PayFlowBaseSchema):
    """Authenticated user profile with active RBAC roles and permissions."""

    id: str
    email: EmailStr
    username: str
    full_name: str
    phone: str | None = None
    is_active: bool
    is_verified: bool
    roles: list[str]
    permissions: list[str]
    last_login_at: datetime | None = None
    created_at: datetime


class UserSessionResponse(PayFlowBaseSchema):
    """Active or historical user login session summary."""

    id: str
    ip_address: str | None = None
    user_agent: str | None = None
    expires_at: datetime
    last_seen_at: datetime
    is_revoked: bool
    revoked_at: datetime | None = None
    created_at: datetime
