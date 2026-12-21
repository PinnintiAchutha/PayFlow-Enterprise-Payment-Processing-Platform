"""Programmatic API client management service (creation, rotation, revocation, lookup)."""

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.core.exceptions import AuthenticationError, AuthorizationError, ValidationError
from app.core.identifiers import generate_api_key, hash_api_key
from app.models.users_merchants import APIClient
from app.repositories.users_merchants import APIClientRepository, MerchantRepository
from app.schemas.users_merchants import (
    APIClientCreatedResponse,
    APIClientCreateRequest,
    APIClientResponse,
)
from app.services.base import BaseService

ALLOWED_API_SCOPES = frozenset(
    {
        "payments:initiate",
        "payments:capture",
        "payments:cancel",
        "payments:read",
        "transactions:read",
        "transactions:export",
        "refunds:create",
        "refunds:read",
        "wallets:read",
        "settlements:read",
        "reports:read",
    }
)


class APIClientService(BaseService):
    """Manages hashed API keys for merchant and developer integrations."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.clients = APIClientRepository(session)
        self.merchants = MerchantRepository(session)

    def _validate_scopes(self, scopes: list[str]) -> list[str]:
        cleaned = sorted({s.strip() for s in scopes if s.strip()})
        if not cleaned:
            raise ValidationError("At least one API scope must be specified.")
        invalid = [s for s in cleaned if s not in ALLOWED_API_SCOPES]
        if invalid:
            raise ValidationError(
                "Unsupported API client scopes requested.",
                details={"invalid_scopes": invalid},
            )
        return cleaned

    def create_client(
        self,
        *,
        owner_user_id: str,
        actor_roles: frozenset[str],
        payload: APIClientCreateRequest,
    ) -> APIClientCreatedResponse:
        """Issue a new simulated API client key and persist only its prefix and SHA-256 hash."""
        if payload.merchant_id is not None:
            merchant = self.merchants.get_or_404(payload.merchant_id, resource_name="Merchant")
            admin_roles = {UserRole.ADMIN.value, UserRole.SUPER_ADMIN.value}
            if merchant.owner_user_id != owner_user_id and not (actor_roles & admin_roles):
                raise AuthorizationError("Cannot create API key for a merchant you do not own.")

        scopes = self._validate_scopes(payload.scopes)
        raw_key, key_prefix, key_hash = generate_api_key("pf_sim")
        expires_at = (
            datetime.now(UTC) + timedelta(days=payload.expires_in_days)
            if payload.expires_in_days
            else None
        )

        client = APIClient(
            merchant_id=payload.merchant_id,
            owner_user_id=owner_user_id,
            client_name=payload.client_name.strip(),
            key_prefix=key_prefix,
            key_hash=key_hash,
            scopes_json=json.dumps(scopes),
            rate_limit_per_minute=payload.rate_limit_per_minute,
            is_active=True,
            expires_at=expires_at,
        )
        self.clients.create(client)
        self.session.commit()
        return self._to_created_response(client, raw_key)

    def list_clients(self, *, owner_user_id: str) -> list[APIClientResponse]:
        """List all non-deleted API clients owned by the user."""
        rows = self.clients.list_for_owner(owner_user_id)
        return [self.to_response(row) for row in rows]

    def rotate_key(
        self,
        *,
        client_id: str,
        owner_user_id: str,
        actor_roles: frozenset[str],
    ) -> APIClientCreatedResponse:
        """Rotate the API key hash for an active client, returning the new raw key once."""
        client = self.clients.get_or_404(client_id, resource_name="APIClient")
        self._assert_access(client, owner_user_id, actor_roles)
        if not client.is_active:
            raise ValidationError("Cannot rotate an already revoked API client.")

        raw_key, key_prefix, key_hash = generate_api_key("pf_sim")
        client.key_prefix = key_prefix
        client.key_hash = key_hash
        self.clients.save(client)
        self.session.commit()
        return self._to_created_response(client, raw_key)

    def revoke_client(
        self,
        *,
        client_id: str,
        owner_user_id: str,
        actor_roles: frozenset[str],
    ) -> APIClientResponse:
        """Revoke an API client key immediately."""
        client = self.clients.get_or_404(client_id, resource_name="APIClient")
        self._assert_access(client, owner_user_id, actor_roles)
        client.is_active = False
        client.revoked_at = datetime.now(UTC)
        self.clients.save(client)
        self.session.commit()
        return self.to_response(client)

    def authenticate_raw_key(self, raw_key: str) -> APIClient:
        """Verify an incoming X-API-Key header and record last_used_at."""
        key_hash = hash_api_key(raw_key.strip())
        client = self.clients.get_active_by_hash(key_hash)
        if client is None:
            raise AuthenticationError("Invalid or revoked API key.")
        now = datetime.now(UTC)
        if client.expires_at is not None:
            exp = client.expires_at
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=UTC)
            if exp <= now:
                raise AuthenticationError("API key has expired.")
        client.last_used_at = now
        self.clients.save(client)
        self.session.commit()
        return client

    def _assert_access(
        self, client: APIClient, owner_user_id: str, actor_roles: frozenset[str]
    ) -> None:
        admin_roles = {UserRole.ADMIN.value, UserRole.SUPER_ADMIN.value}
        if client.owner_user_id != owner_user_id and not (actor_roles & admin_roles):
            raise AuthorizationError("You do not have permission to manage this API client.")

    def to_response(self, client: APIClient) -> APIClientResponse:
        """Serialize APIClient without secret key material."""
        return APIClientResponse(
            id=client.id,
            merchant_id=client.merchant_id,
            owner_user_id=client.owner_user_id,
            client_name=client.client_name,
            key_prefix=client.key_prefix,
            scopes=json.loads(client.scopes_json),
            rate_limit_per_minute=client.rate_limit_per_minute,
            is_active=client.is_active,
            last_used_at=client.last_used_at,
            expires_at=client.expires_at,
            revoked_at=client.revoked_at,
            created_at=client.created_at,
        )

    def _to_created_response(self, client: APIClient, raw_key: str) -> APIClientCreatedResponse:
        base = self.to_response(client)
        return APIClientCreatedResponse(**base.model_dump(), raw_api_key=raw_key)
