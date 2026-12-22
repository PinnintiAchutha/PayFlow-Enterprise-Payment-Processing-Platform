"""Multi-approver dual-control maker-checker governance workflow for privileged actions."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from app.core.exceptions import AuthorizationError, ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference


class GovernanceActionType(StrEnum):
    """High-risk administrative operations requiring dual-control approval."""

    MANUAL_LEDGER_ADJUSTMENT = "manual_ledger_adjustment"
    LARGE_REFUND_OVERRIDE = "large_refund_override"
    MERCHANT_SUSPENSION = "merchant_suspension"
    AUDIT_RETENTION_PURGE = "audit_retention_purge"
    WALLET_LIMIT_OVERRIDE = "wallet_limit_override"
    FEE_SCHEDULE_EXCEPTION = "fee_schedule_exception"


class ApprovalStatus(StrEnum):
    """Lifecycle states of a maker-checker approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ApprovalVote:
    """Individual checker vote with rationale and timestamp."""

    approver_user_id: str
    approver_role: str
    decision: str  # approve or reject
    notes: str
    voted_at: datetime


@dataclass
class DualControlRequest:
    """Sensitive administrative operation awaiting independent second-person approval."""

    request_reference: str
    action_type: GovernanceActionType
    target_resource_type: str
    target_resource_id: str
    maker_user_id: str
    maker_role: str
    payload: dict[str, Any]
    justification: str
    required_approvals: int
    status: ApprovalStatus
    expires_at: datetime
    votes: list[ApprovalVote] = field(default_factory=list)
    executed_by: str | None = None
    executed_at: datetime | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def approvals_count(self) -> int:
        """Count affirmative checker votes."""
        return sum(1 for v in self.votes if v.decision == "approve")

    @property
    def rejections_count(self) -> int:
        """Count rejection votes."""
        return sum(1 for v in self.votes if v.decision == "reject")


class DualControlEngine:
    """Enforces maker-checker separation of duties across sensitive platform mutations."""

    def __init__(self, *, default_ttl_hours: int = 24) -> None:
        self.default_ttl_hours = max(1, default_ttl_hours)
        self._requests: dict[str, DualControlRequest] = {}

    def submit_request(
        self,
        *,
        action_type: GovernanceActionType,
        target_resource_type: str,
        target_resource_id: str,
        maker_user_id: str,
        maker_role: str,
        payload: dict[str, Any],
        justification: str,
        required_approvals: int = 1,
        ttl_hours: int | None = None,
        now: datetime | None = None,
    ) -> DualControlRequest:
        """Submit a new sensitive operation into the pending checker approval queue."""
        if len(justification.strip()) < 5:
            raise ValidationError("Justification must be at least 5 characters.")
        if required_approvals < 1 or required_approvals > 5:
            raise ValidationError("required_approvals must be between 1 and 5.")
        if not target_resource_id.strip():
            raise ValidationError("target_resource_id cannot be blank.")

        ts = now or datetime.now(UTC)
        ttl = ttl_hours if ttl_hours is not None else self.default_ttl_hours
        if ttl < 1 or ttl > 168:
            raise ValidationError("Approval TTL must be between 1 and 168 hours.")

        req = DualControlRequest(
            request_reference=generate_reference("dcr"),
            action_type=action_type,
            target_resource_type=target_resource_type.strip(),
            target_resource_id=target_resource_id.strip(),
            maker_user_id=maker_user_id,
            maker_role=maker_role,
            payload=dict(payload),
            justification=justification.strip(),
            required_approvals=required_approvals,
            status=ApprovalStatus.PENDING,
            expires_at=ts + timedelta(hours=ttl),
            created_at=ts,
            updated_at=ts,
        )
        self._requests[req.request_reference] = req
        return req

    def get_request(self, request_reference: str) -> DualControlRequest:
        """Retrieve a dual-control request by reference or raise NotFoundError."""
        req = self._requests.get(request_reference)
        if req is None:
            raise NotFoundError(
                "DualControlRequest not found.",
                details={"request_reference": request_reference},
            )
        return req

    def list_requests(
        self,
        *,
        status: ApprovalStatus | None = None,
        action_type: GovernanceActionType | None = None,
    ) -> list[DualControlRequest]:
        """List dual-control requests filtered by lifecycle status and action type."""
        items = list(self._requests.values())
        if status is not None:
            items = [r for r in items if r.status == status]
        if action_type is not None:
            items = [r for r in items if r.action_type == action_type]
        return sorted(items, key=lambda r: r.created_at, reverse=True)

    def vote(
        self,
        request_reference: str,
        *,
        approver_user_id: str,
        approver_role: str,
        decision: str,
        notes: str = "",
        now: datetime | None = None,
    ) -> DualControlRequest:
        """Record an independent checker decision enforcing separation of duties."""
        req = self.get_request(request_reference)
        ts = now or datetime.now(UTC)

        if req.status != ApprovalStatus.PENDING:
            raise ConflictError(
                f"Cannot vote on request in status '{req.status.value}'."
            )
        if ts > req.expires_at:
            req.status = ApprovalStatus.EXPIRED
            req.updated_at = ts
            raise ConflictError("Dual-control approval request has expired.")

        if approver_user_id == req.maker_user_id:
            raise AuthorizationError(
                "Separation of duties violation: maker cannot approve or reject own request."
            )
        if any(v.approver_user_id == approver_user_id for v in req.votes):
            raise ConflictError("Checker has already submitted a vote for this request.")

        clean_decision = decision.strip().lower()
        if clean_decision not in {"approve", "reject"}:
            raise ValidationError("Vote decision must be 'approve' or 'reject'.")
        if clean_decision == "reject" and len(notes.strip()) < 3:
            raise ValidationError("Rejection vote requires explanatory notes.")

        req.votes.append(
            ApprovalVote(
                approver_user_id=approver_user_id,
                approver_role=approver_role,
                decision=clean_decision,
                notes=notes.strip(),
                voted_at=ts,
            )
        )
        if clean_decision == "reject":
            req.status = ApprovalStatus.REJECTED
        elif req.approvals_count >= req.required_approvals:
            req.status = ApprovalStatus.APPROVED
        req.updated_at = ts
        return req

    def cancel_request(
        self,
        request_reference: str,
        *,
        actor_user_id: str,
        now: datetime | None = None,
    ) -> DualControlRequest:
        """Allow the originating maker to withdraw an unapproved pending request."""
        req = self.get_request(request_reference)
        if req.maker_user_id != actor_user_id:
            raise AuthorizationError("Only the originating maker can cancel this request.")
        if req.status != ApprovalStatus.PENDING:
            raise ConflictError(
                f"Cannot cancel request in status '{req.status.value}'."
            )
        ts = now or datetime.now(UTC)
        req.status = ApprovalStatus.CANCELLED
        req.updated_at = ts
        return req

    def mark_executed(
        self,
        request_reference: str,
        *,
        executor_user_id: str,
        now: datetime | None = None,
    ) -> DualControlRequest:
        """Mark a quorum-approved dual-control request as executed once."""
        req = self.get_request(request_reference)
        if req.status != ApprovalStatus.APPROVED:
            raise ConflictError(
                f"Request must be APPROVED before execution (current='{req.status.value}')."
            )
        ts = now or datetime.now(UTC)
        if ts > req.expires_at:
            req.status = ApprovalStatus.EXPIRED
            req.updated_at = ts
            raise ConflictError("Approved dual-control request has expired prior to execution.")

        req.status = ApprovalStatus.EXECUTED
        req.executed_by = executor_user_id
        req.executed_at = ts
        req.updated_at = ts
        return req
