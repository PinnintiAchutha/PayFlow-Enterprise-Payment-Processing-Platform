"""JWT token creation, verification, and typed payload helpers."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import jwt
from jwt import InvalidTokenError

from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError
from app.core.identifiers import generate_uuid

TokenType = Literal["access", "refresh", "verification"]


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Validated claims extracted from a PayFlow JWT."""

    sub: str
    jti: str
    token_type: TokenType
    session_id: str | None
    roles: tuple[str, ...]
    permissions: tuple[str, ...]
    exp: datetime
    iat: datetime


def _encode_jwt(
    *,
    subject: str,
    token_type: TokenType,
    expires_delta: timedelta,
    session_id: str | None = None,
    roles: list[str] | None = None,
    permissions: list[str] | None = None,
    jti: str | None = None,
    settings: Settings | None = None,
) -> tuple[str, str, datetime]:
    cfg = settings or get_settings()
    now = datetime.now(UTC)
    exp = now + expires_delta
    token_id = jti or generate_uuid()
    claims = {
        "sub": subject,
        "jti": token_id,
        "type": token_type,
        "sid": session_id,
        "roles": roles or [],
        "perms": permissions or [],
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
    }
    encoded = jwt.encode(claims, cfg.secret_key, algorithm=cfg.jwt_algorithm)
    return encoded, token_id, exp


def create_access_token(
    *,
    user_id: str,
    session_id: str,
    roles: list[str],
    permissions: list[str],
    settings: Settings | None = None,
) -> tuple[str, str, datetime]:
    """Issue a short-lived signed JWT access token."""
    cfg = settings or get_settings()
    return _encode_jwt(
        subject=user_id,
        token_type="access",
        expires_delta=timedelta(minutes=cfg.access_token_expire_minutes),
        session_id=session_id,
        roles=roles,
        permissions=permissions,
        settings=cfg,
    )


def create_refresh_token(
    *,
    user_id: str,
    session_id: str,
    settings: Settings | None = None,
) -> tuple[str, str, datetime]:
    """Issue a longer-lived signed JWT refresh token bound to a user session."""
    cfg = settings or get_settings()
    return _encode_jwt(
        subject=user_id,
        token_type="refresh",
        expires_delta=timedelta(days=cfg.refresh_token_expire_days),
        session_id=session_id,
        settings=cfg,
    )


def create_verification_token(
    *,
    user_id: str,
    expires_hours: int = 24,
    settings: Settings | None = None,
) -> tuple[str, str, datetime]:
    """Issue an account verification token."""
    return _encode_jwt(
        subject=user_id,
        token_type="verification",
        expires_delta=timedelta(hours=expires_hours),
        settings=settings,
    )


def decode_token(
    token: str,
    *,
    expected_type: TokenType | None = None,
    settings: Settings | None = None,
) -> TokenPayload:
    """Decode and validate a JWT signature, expiration, and optional token type."""
    cfg = settings or get_settings()
    try:
        raw = jwt.decode(token, cfg.secret_key, algorithms=[cfg.jwt_algorithm])
    except InvalidTokenError as exc:
        raise AuthenticationError("Invalid or expired authentication token.") from exc

    token_type = raw.get("type")
    if expected_type is not None and token_type != expected_type:
        raise AuthenticationError(f"Expected {expected_type} token.")

    subject = raw.get("sub")
    jti = raw.get("jti")
    if not subject or not jti:
        raise AuthenticationError("Malformed authentication token claims.")

    return TokenPayload(
        sub=str(subject),
        jti=str(jti),
        token_type=token_type,
        session_id=raw.get("sid"),
        roles=tuple(raw.get("roles") or ()),
        permissions=tuple(raw.get("perms") or ()),
        exp=datetime.fromtimestamp(raw["exp"], tz=UTC),
        iat=datetime.fromtimestamp(raw["iat"], tz=UTC),
    )
