"""Idempotency key enforcement preventing duplicate financial mutations."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import IdempotencyConflictError
from app.core.identifiers import hash_request_payload
from app.models.payments_wallets import IdempotencyRecord


@dataclass(frozen=True, slots=True)
class CachedIdempotentResponse:
    """Replayed response payload from a prior idempotent execution."""

    status_code: int
    body: dict[str, Any]
    resource_reference: str | None


class IdempotencyService:
    """Stores and validates idempotency records per actor, endpoint, and key."""

    def __init__(self, session: Session, *, ttl_hours: int = 24) -> None:
        self.session = session
        self.ttl_hours = ttl_hours

    def check_or_replay(
        self,
        *,
        actor_id: str,
        endpoint: str,
        idempotency_key: str,
        request_payload: Any,
    ) -> CachedIdempotentResponse | None:
        """Return cached response if key matches payload; raise on payload mismatch."""
        stmt = select(IdempotencyRecord).where(
            IdempotencyRecord.actor_id == actor_id,
            IdempotencyRecord.endpoint == endpoint,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
        existing = self.session.execute(stmt).scalar_one_or_none()
        if existing is None:
            return None

        now = datetime.now(UTC)
        exp = existing.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp <= now:
            self.session.delete(existing)
            self.session.flush()
            return None

        incoming_hash = hash_request_payload(request_payload)
        if existing.request_hash != incoming_hash:
            raise IdempotencyConflictError(
                "Idempotency-Key was already used with a different request payload.",
                details={"idempotency_key": idempotency_key, "endpoint": endpoint},
            )

        return CachedIdempotentResponse(
            status_code=existing.response_status_code,
            body=json.loads(existing.response_body_json),
            resource_reference=existing.resource_reference,
        )

    def save_response(
        self,
        *,
        actor_id: str,
        endpoint: str,
        idempotency_key: str,
        request_payload: Any,
        status_code: int,
        response_body: dict[str, Any],
        resource_reference: str | None = None,
    ) -> IdempotencyRecord:
        """Persist an idempotent operation outcome."""
        record = IdempotencyRecord(
            actor_id=actor_id,
            endpoint=endpoint,
            idempotency_key=idempotency_key,
            request_hash=hash_request_payload(request_payload),
            response_status_code=status_code,
            response_body_json=json.dumps(response_body, default=str),
            resource_reference=resource_reference,
            expires_at=datetime.now(UTC) + timedelta(hours=self.ttl_hours),
        )
        self.session.add(record)
        self.session.flush()
        return record
