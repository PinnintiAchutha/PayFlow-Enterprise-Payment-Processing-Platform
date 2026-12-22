"""Pydantic schemas for dual-control maker-checker governance approvals."""

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.audit.dual_control import ApprovalStatus, GovernanceActionType
from app.schemas.common import PayFlowBaseSchema


class DualControlCreateRequest(PayFlowBaseSchema):
    """Maker payload proposing a privileged dual-control action."""

    action_type: GovernanceActionType
    target_resource_type: str = Field(..., min_length=2, max_length=64)
    target_resource_id: str = Field(..., min_length=2, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)
    justification: str = Field(..., min_length=5, max_length=1000)
    required_approvals: int = Field(default=1, ge=1, le=5)
    ttl_hours: int = Field(default=24, ge=1, le=168)


class DualControlVoteRequest(PayFlowBaseSchema):
    """Checker payload approving or rejecting a pending dual-control proposal."""

    decision: Literal["approve", "reject"]
    notes: str = Field(default="", max_length=1000)


class ApprovalVoteResponse(PayFlowBaseSchema):
    """Serialized individual checker vote."""

    approver_user_id: str
    approver_role: str
    decision: str
    notes: str
    voted_at: datetime


class DualControlResponse(PayFlowBaseSchema):
    """Serialized dual-control request state and vote tally."""

    request_reference: str
    action_type: GovernanceActionType
    target_resource_type: str
    target_resource_id: str
    maker_user_id: str
    maker_role: str
    payload: dict[str, Any]
    justification: str
    required_approvals: int
    approvals_count: int
    rejections_count: int
    status: ApprovalStatus
    expires_at: datetime
    votes: list[ApprovalVoteResponse]
    executed_by: str | None = None
    executed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
