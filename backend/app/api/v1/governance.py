"""Multi-approver dual-control maker-checker governance REST endpoints."""

import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query, Request, status

from app.audit.dual_control import (
    ApprovalStatus,
    DualControlEngine,
    DualControlRequest,
    GovernanceActionType,
)
from app.schemas.common import SuccessResponse
from app.schemas.governance import (
    ApprovalVoteResponse,
    DualControlCreateRequest,
    DualControlResponse,
    DualControlVoteRequest,
)
from app.security.dependencies import AuthPrincipal, require_permissions
from app.security.rbac import PermissionCode

router = APIRouter(prefix="/governance", tags=["Dual-Control Governance"])

_GOV_LOCK = threading.Lock()
_GOV_ENGINE = DualControlEngine()


def reset_governance_for_tests() -> None:
    """Reset in-memory dual-control store cleanly between integration tests."""
    global _GOV_ENGINE
    with _GOV_LOCK:
        _GOV_ENGINE = DualControlEngine()


def _serialize_request(req: DualControlRequest) -> DualControlResponse:
    return DualControlResponse(
        request_reference=req.request_reference,
        action_type=req.action_type,
        target_resource_type=req.target_resource_type,
        target_resource_id=req.target_resource_id,
        maker_user_id=req.maker_user_id,
        maker_role=req.maker_role,
        payload=req.payload,
        justification=req.justification,
        required_approvals=req.required_approvals,
        approvals_count=req.approvals_count,
        rejections_count=req.rejections_count,
        status=req.status,
        expires_at=req.expires_at,
        votes=[ApprovalVoteResponse.model_validate(asdict(v)) for v in req.votes],
        executed_by=req.executed_by,
        executed_at=req.executed_at,
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


@router.post(
    "/requests",
    status_code=status.HTTP_201_CREATED,
    response_model=SuccessResponse[DualControlResponse],
)
def submit_dual_control_request(
    payload: DualControlCreateRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[DualControlResponse]:
    """Propose a sensitive action requiring independent checker sign-off."""
    primary_role = next(iter(sorted(principal.roles)), "admin")
    with _GOV_LOCK:
        created = _GOV_ENGINE.submit_request(
            action_type=payload.action_type,
            target_resource_type=payload.target_resource_type,
            target_resource_id=payload.target_resource_id,
            maker_user_id=principal.user.id,
            maker_role=primary_role,
            payload=payload.payload,
            justification=payload.justification,
            required_approvals=payload.required_approvals,
            ttl_hours=payload.ttl_hours,
        )
    return SuccessResponse(
        message="Dual-control approval request submitted.",
        data=_serialize_request(created),
        request_id=getattr(request.state, "request_id", None),
    )


@router.get("/requests", response_model=SuccessResponse[list[DualControlResponse]])
def list_dual_control_requests(
    request: Request,
    status_filter: ApprovalStatus | None = Query(default=None, alias="status"),
    action_type: GovernanceActionType | None = Query(default=None),
    _: AuthPrincipal = Depends(require_permissions(PermissionCode.AUDIT_READ)),
) -> SuccessResponse[list[DualControlResponse]]:
    """List pending and historical dual-control requests."""
    with _GOV_LOCK:
        items = _GOV_ENGINE.list_requests(status=status_filter, action_type=action_type)
    return SuccessResponse(
        message="Dual-control requests retrieved.",
        data=[_serialize_request(item) for item in items],
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/requests/{request_reference}/vote",
    response_model=SuccessResponse[DualControlResponse],
)
def vote_dual_control_request(
    request_reference: str,
    payload: DualControlVoteRequest,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[DualControlResponse]:
    """Submit a checker approval or rejection enforcing strict separation of duties."""
    primary_role = next(iter(sorted(principal.roles)), "admin")
    with _GOV_LOCK:
        updated = _GOV_ENGINE.vote(
            request_reference,
            approver_user_id=principal.user.id,
            approver_role=primary_role,
            decision=payload.decision,
            notes=payload.notes,
        )
    return SuccessResponse(
        message=f"Dual-control vote recorded ({updated.status.value}).",
        data=_serialize_request(updated),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/requests/{request_reference}/cancel",
    response_model=SuccessResponse[DualControlResponse],
)
def cancel_dual_control_request(
    request_reference: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[DualControlResponse]:
    """Allow the maker to withdraw a pending dual-control proposal."""
    with _GOV_LOCK:
        cancelled = _GOV_ENGINE.cancel_request(
            request_reference,
            actor_user_id=principal.user.id,
        )
    return SuccessResponse(
        message="Dual-control request cancelled.",
        data=_serialize_request(cancelled),
        request_id=getattr(request.state, "request_id", None),
    )


@router.post(
    "/requests/{request_reference}/execute",
    response_model=SuccessResponse[DualControlResponse],
)
def execute_dual_control_request(
    request_reference: str,
    request: Request,
    principal: AuthPrincipal = Depends(require_permissions(PermissionCode.ADMIN_DASHBOARD)),
) -> SuccessResponse[DualControlResponse]:
    """Mark a quorum-approved dual-control request executed once."""
    with _GOV_LOCK:
        executed = _GOV_ENGINE.mark_executed(
            request_reference,
            executor_user_id=principal.user.id,
        )
    return SuccessResponse(
        message="Dual-control request marked executed.",
        data=_serialize_request(executed),
        request_id=getattr(request.state, "request_id", None),
    )
