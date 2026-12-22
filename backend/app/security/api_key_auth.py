"""Programmatic X-API-Key credential verification and scope enforcement."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import API_KEY_HEADER
from app.core.database import get_db
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.identifiers import hash_api_key
from app.models.auth import User
from app.models.users_merchants import APIClient


@dataclass(frozen=True, slots=True)
class APIKeyPrincipal:
    """Authenticated programmatic API client identity and granted scopes."""

    api_client: APIClient
    owner_user: User
    scopes: frozenset[str]

    def has_scope(self, scope: str) -> bool:
        """Return True if the client grants the required scope or wildcard."""
        return "*" in self.scopes or scope in self.scopes


def authenticate_api_key(
    raw_key: str,
    session: Session,
    *,
    now: datetime | None = None,
) -> APIKeyPrincipal:
    """Verify raw X-API-Key against stored SHA-256 hash, status, and expiration."""
    cleaned = raw_key.strip()
    if not cleaned:
        raise AuthenticationError("Missing API key header.")

    key_hash = hash_api_key(cleaned)
    client = session.execute(
        select(APIClient).where(
            APIClient.key_hash == key_hash,
            APIClient.is_deleted.is_(False),
        )
    ).scalar_one_or_none()
    if client is None:
        raise AuthenticationError("Invalid API key.")

    if not client.is_active or client.revoked_at is not None:
        raise AuthenticationError("API key has been revoked or deactivated.")

    current = now or datetime.now(UTC)
    if client.expires_at is not None:
        exp = client.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp <= current:
            raise AuthenticationError("API key has expired.")

    owner = session.execute(
        select(User).where(User.id == client.owner_user_id)
    ).scalar_one_or_none()
    if owner is None or not owner.is_active:
        raise AuthorizationError("API client owner account is inactive.")

    try:
        raw_scopes = json.loads(client.scopes_json or "[]")
        scopes = (
            frozenset(str(s) for s in raw_scopes)
            if isinstance(raw_scopes, list)
            else frozenset()
        )
    except json.JSONDecodeError:
        scopes = frozenset()

    client.last_used_at = current
    session.add(client)
    session.flush()
    return APIKeyPrincipal(api_client=client, owner_user=owner, scopes=scopes)


def get_api_key_principal(
    x_api_key: str | None = Header(default=None, alias=API_KEY_HEADER),
    db: Session = Depends(get_db),
) -> APIKeyPrincipal:
    """FastAPI dependency validating ``X-API-Key`` header for programmatic routes."""
    if not x_api_key:
        raise AuthenticationError(f"Header '{API_KEY_HEADER}' is required.")
    return authenticate_api_key(x_api_key, db)


def require_api_scopes(*required_scopes: str):
    """Dependency factory enforcing required scope strings on API client keys."""

    def _dependency(principal: APIKeyPrincipal = Depends(get_api_key_principal)) -> APIKeyPrincipal:
        missing = [s for s in required_scopes if not principal.has_scope(s)]
        if missing:
            raise AuthorizationError(
                "API key lacks required scopes.",
                details={"missing_scopes": missing},
            )
        return principal

    return _dependency
