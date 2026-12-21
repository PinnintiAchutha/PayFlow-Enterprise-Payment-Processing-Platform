"""Hash-chained AuditLog writer, tamper verification, PII redaction, and retention policy."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.identifiers import generate_reference
from app.core.logging import redact_sensitive_data
from app.models.finance_compliance import AuditLog
from app.repositories.audit import APIUsageLogRepository, AuditLogRepository
from app.schemas.audit import (
    APIUsageLogResponse,
    APIUsageSummaryResponse,
    AuditChainVerifyResponse,
    AuditLogResponse,
    RetentionPolicyResult,
)
from app.services.base import BaseService

GENESIS_AUDIT_HASH = "0" * 64
LOGIN_AUDIT_ACTIONS = (
    "auth.login_success",
    "auth.login_failed",
    "auth.logout",
)
PERMISSION_AUDIT_ACTIONS = (
    "auth.role_assigned",
    "auth.password_changed",
)


class AuditService(BaseService):
    """Records tamper-evident hash-chained audit trails and enforces retention policies."""

    def __init__(
        self,
        session: Session,
        *,
        settings: Settings | None = None,
    ) -> None:
        super().__init__(session)
        self.settings = settings or get_settings()
        self.audit_logs = AuditLogRepository(session)
        self.api_usage = APIUsageLogRepository(session)

    @staticmethod
    def compute_entry_hash(
        *,
        previous_hash: str,
        event_reference: str,
        actor_user_id: str | None,
        action: str,
        resource_type: str,
        resource_id: str | None,
        details_json: str,
    ) -> str:
        """Compute deterministic SHA-256 digest linking each audit entry to its predecessor."""
        canonical = "|".join(
            [
                previous_hash,
                event_reference,
                actor_user_id or "",
                action,
                resource_type,
                resource_id or "",
                details_json,
            ]
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def record_event(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: str | None = None,
        actor_user_id: str | None = None,
        actor_role: str | None = None,
        ip_address: str | None = None,
        details: dict[str, Any] | None = None,
        retention_days: int | None = None,
        commit: bool = False,
    ) -> AuditLogResponse:
        """Mask sensitive fields, chain previous_hash -> entry_hash, and append AuditLog."""
        latest = self.audit_logs.get_latest_entry()
        previous_hash = latest.entry_hash if latest is not None else GENESIS_AUDIT_HASH

        sanitized_details = redact_sensitive_data(details or {})
        details_json = json.dumps(sanitized_details, sort_keys=True, default=str)
        event_ref = generate_reference("aud")

        entry_hash = self.compute_entry_hash(
            previous_hash=previous_hash,
            event_reference=event_ref,
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details_json=details_json,
        )

        days = retention_days if retention_days is not None else self.settings.audit_retention_days
        retention_until = datetime.now(UTC) + timedelta(days=days)

        entry = AuditLog(
            event_reference=event_ref,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            ip_address=ip_address,
            previous_hash=previous_hash,
            entry_hash=entry_hash,
            details_json=details_json,
            retention_until=retention_until,
        )
        self.audit_logs.create(entry)
        if commit:
            self.session.commit()
        return AuditLogResponse.from_orm_model(entry)

    def verify_hash_chain(self) -> AuditChainVerifyResponse:
        """Walk chronological audit logs verifying integrity of every hash link."""
        entries = self.audit_logs.list_chronological()
        expected_prev = GENESIS_AUDIT_HASH

        for entry in entries:
            if entry.previous_hash != expected_prev:
                return AuditChainVerifyResponse(
                    total_entries=len(entries),
                    is_valid=False,
                    broken_at_reference=entry.event_reference,
                    reason="previous_hash mismatch detected.",
                )
            recomputed = self.compute_entry_hash(
                previous_hash=entry.previous_hash,
                event_reference=entry.event_reference,
                actor_user_id=entry.actor_user_id,
                action=entry.action,
                resource_type=entry.resource_type,
                resource_id=entry.resource_id,
                details_json=entry.details_json,
            )
            if entry.entry_hash != recomputed:
                return AuditChainVerifyResponse(
                    total_entries=len(entries),
                    is_valid=False,
                    broken_at_reference=entry.event_reference,
                    reason="entry_hash tamper detected.",
                )
            expected_prev = entry.entry_hash

        return AuditChainVerifyResponse(
            total_entries=len(entries),
            is_valid=True,
        )

    def list_logs(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        actor_user_id: str | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
    ) -> tuple[list[AuditLogResponse], int]:
        """List paginated, filtered audit events."""
        rows, total = self.audit_logs.search_logs(
            offset=offset,
            limit=limit,
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
        )
        return [AuditLogResponse.from_orm_model(row) for row in rows], total

    def list_login_history(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        actor_user_id: str | None = None,
    ) -> tuple[list[AuditLogResponse], int]:
        """Query authentication success, failure, and logout history."""
        rows, total = self.audit_logs.search_logs(
            offset=offset,
            limit=limit,
            actor_user_id=actor_user_id,
            actions=LOGIN_AUDIT_ACTIONS,
        )
        return [AuditLogResponse.from_orm_model(row) for row in rows], total

    def list_permission_changes(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
    ) -> tuple[list[AuditLogResponse], int]:
        """Query role assignments and password rotation audit events."""
        rows, total = self.audit_logs.search_logs(
            offset=offset,
            limit=limit,
            actions=PERMISSION_AUDIT_ACTIONS,
        )
        return [AuditLogResponse.from_orm_model(row) for row in rows], total

    def purge_expired_logs(
        self,
        *,
        as_of: datetime | None = None,
        actor_user_id: str | None = None,
        commit: bool = True,
    ) -> RetentionPolicyResult:
        """Delete expired audit logs past retention_until and record retention summary."""
        cutoff = as_of or datetime.now(UTC)
        purged = self.audit_logs.purge_expired(as_of=cutoff)
        self.record_event(
            action="audit.retention_purge",
            resource_type="audit_log",
            actor_user_id=actor_user_id,
            details={"purged_entries": purged, "cutoff": cutoff.isoformat()},
            commit=commit,
        )
        return RetentionPolicyResult(purged_entries=purged, cutoff_timestamp=cutoff)

    def get_api_usage_summary(self) -> APIUsageSummaryResponse:
        """Return API request counts, error rate, and average latency."""
        from decimal import Decimal

        from app.core.money import quantize_amount

        stats = self.api_usage.summarize_usage()
        total = int(stats["total_requests"])  # type: ignore[arg-type]
        errors = int(stats["error_requests"])  # type: ignore[arg-type]
        err_rate = (
            quantize_amount((Decimal(errors) / Decimal(total)) * Decimal("100"))
            if total > 0
            else Decimal("0.00")
        )
        return APIUsageSummaryResponse(
            total_requests=total,
            error_requests=errors,
            error_rate_percent=err_rate,
            average_latency_ms=quantize_amount(str(stats["average_latency_ms"])),
        )

    def list_api_usage(
        self,
        *,
        offset: int = 0,
        limit: int = 50,
        user_id: str | None = None,
        method: str | None = None,
        path_prefix: str | None = None,
    ) -> tuple[list[APIUsageLogResponse], int]:
        """List API request telemetry entries."""
        rows, total = self.api_usage.list_usage(
            offset=offset,
            limit=limit,
            user_id=user_id,
            method=method,
            path_prefix=path_prefix,
        )
        return [APIUsageLogResponse.model_validate(row) for row in rows], total
