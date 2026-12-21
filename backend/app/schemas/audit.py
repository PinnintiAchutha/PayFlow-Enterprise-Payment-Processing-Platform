"""Pydantic schemas for audit logs, hash-chain verification, retention, and API usage."""

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field

from app.schemas.common import PayFlowBaseSchema


class AuditLogResponse(PayFlowBaseSchema):
    """Serialized audit trail event."""

    id: str
    event_reference: str
    actor_user_id: str | None = None
    actor_role: str | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    ip_address: str | None = None
    previous_hash: str
    entry_hash: str
    details: dict[str, Any] = Field(default_factory=dict)
    retention_until: datetime | None = None
    created_at: datetime

    @classmethod
    def from_orm_model(cls, log: Any) -> "AuditLogResponse":
        """Parse JSON details cleanly from an ORM AuditLog row."""
        try:
            details = json.loads(log.details_json or "{}")
            if not isinstance(details, dict):
                details = {"raw": details}
        except json.JSONDecodeError:
            details = {}
        return cls(
            id=log.id,
            event_reference=log.event_reference,
            actor_user_id=log.actor_user_id,
            actor_role=log.actor_role,
            action=log.action,
            resource_type=log.resource_type,
            resource_id=log.resource_id,
            ip_address=log.ip_address,
            previous_hash=log.previous_hash,
            entry_hash=log.entry_hash,
            details=details,
            retention_until=log.retention_until,
            created_at=log.created_at,
        )


class AuditChainVerifyResponse(PayFlowBaseSchema):
    """Result of verifying the cryptographic integrity of audit_logs."""

    total_entries: int
    is_valid: bool
    broken_at_reference: str | None = None
    reason: str | None = None


class RetentionPolicyResult(PayFlowBaseSchema):
    """Outcome of executing audit log retention cleanup."""

    purged_entries: int
    cutoff_timestamp: datetime


class APIUsageLogResponse(PayFlowBaseSchema):
    """Serialized API request telemetry record."""

    id: str
    api_client_id: str | None = None
    user_id: str | None = None
    request_id: str | None = None
    method: str
    path: str
    status_code: int
    latency_ms: int
    ip_address: str | None = None
    created_at: datetime


class APIUsageSummaryResponse(PayFlowBaseSchema):
    """Aggregated API request rate, error ratio, and latency telemetry."""

    total_requests: int
    error_requests: int
    error_rate_percent: Decimal
    average_latency_ms: Decimal
