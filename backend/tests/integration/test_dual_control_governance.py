"""Unit and integration tests for Dual-Control Maker-Checker Governance workflows."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.governance import reset_governance_for_tests
from app.audit.dual_control import (
    ApprovalStatus,
    DualControlEngine,
    GovernanceActionType,
)
from app.core.config import Settings
from app.core.constants import UserRole
from app.core.exceptions import AuthorizationError, ConflictError
from app.core.seeder import EnterpriseSeeder
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_dual_control_unit_quorum_separation_of_duties_and_expiration() -> None:
    """Verify maker self-approval blocks, multi-checker quorum, cancellation, and expiry."""
    engine = DualControlEngine(default_ttl_hours=12)
    t0 = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)

    req = engine.submit_request(
        action_type=GovernanceActionType.MANUAL_LEDGER_ADJUSTMENT,
        target_resource_type="ledger_journal",
        target_resource_id="jrn_adj_100",
        maker_user_id="usr_maker",
        maker_role="admin",
        payload={"amount": "25000.00", "currency": "USD"},
        justification="Quarter-end clearing suspense write-off",
        required_approvals=2,
        now=t0,
    )
    assert req.status == ApprovalStatus.PENDING

    # Maker self-approval forbidden
    with pytest.raises(AuthorizationError, match="maker cannot approve"):
        engine.vote(
            req.request_reference,
            approver_user_id="usr_maker",
            approver_role="super_admin",
            decision="approve",
            now=t0 + timedelta(minutes=5),
        )

    # Execute before approval rejected
    with pytest.raises(ConflictError, match="APPROVED"):
        engine.mark_executed(
            req.request_reference,
            executor_user_id="usr_maker",
            now=t0 + timedelta(minutes=6),
        )

    # Checker 1 approves -> still PENDING needing 2nd signature
    after_v1 = engine.vote(
        req.request_reference,
        approver_user_id="usr_checker_1",
        approver_role="super_admin",
        decision="approve",
        notes="Verified invoice",
        now=t0 + timedelta(minutes=10),
    )
    assert after_v1.status == ApprovalStatus.PENDING
    assert after_v1.approvals_count == 1

    # Checker 1 duplicate vote rejected
    with pytest.raises(ConflictError, match="already submitted"):
        engine.vote(
            req.request_reference,
            approver_user_id="usr_checker_1",
            approver_role="super_admin",
            decision="approve",
            now=t0 + timedelta(minutes=12),
        )

    # Checker 2 approves -> quorum reached -> APPROVED -> mark_executed succeeds once
    after_v2 = engine.vote(
        req.request_reference,
        approver_user_id="usr_checker_2",
        approver_role="admin",
        decision="approve",
        notes="Second sign-off confirmed",
        now=t0 + timedelta(minutes=15),
    )
    assert after_v2.status == ApprovalStatus.APPROVED

    executed = engine.mark_executed(
        req.request_reference,
        executor_user_id="usr_maker",
        now=t0 + timedelta(minutes=20),
    )
    assert executed.status == ApprovalStatus.EXECUTED

    with pytest.raises(ConflictError):
        engine.mark_executed(req.request_reference, executor_user_id="usr_maker")

    # Expiration guard
    exp_req = engine.submit_request(
        action_type=GovernanceActionType.AUDIT_RETENTION_PURGE,
        target_resource_type="audit_logs",
        target_resource_id="retention_batch_01",
        maker_user_id="usr_maker",
        maker_role="admin",
        payload={},
        justification="Routine expired log cleanup",
        required_approvals=1,
        ttl_hours=1,
        now=t0,
    )
    with pytest.raises(ConflictError, match="expired"):
        engine.vote(
            exp_req.request_reference,
            approver_user_id="usr_checker_1",
            approver_role="super_admin",
            decision="approve",
            now=t0 + timedelta(hours=2),
        )


def test_dual_control_rest_endpoints_separation_of_duties_and_rbac(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Exercise maker/checker HTTP endpoints, self-vote 403 block, and rejection path."""
    reset_governance_for_tests()
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    maker, maker_tok = auth.register_user(
        RegisterRequest(
            email="gov_maker@example.com",
            username="gov_maker",
            password="AdminPass!2026",
            full_name="Gov Maker Admin",
        )
    )
    auth.assign_role(target_user_id=maker.id, role_name=UserRole.ADMIN, actor_id=maker.id)

    checker, checker_tok = auth.register_user(
        RegisterRequest(
            email="gov_checker@example.com",
            username="gov_checker",
            password="AdminPass!2026",
            full_name="Gov Checker SuperAdmin",
        )
    )
    auth.assign_role(
        target_user_id=checker.id, role_name=UserRole.SUPER_ADMIN, actor_id=maker.id
    )

    _, cust_tok = auth.register_user(
        RegisterRequest(
            email="gov_cust@example.com",
            username="gov_cust",
            password="CustPass!2026",
            full_name="Gov Customer",
        )
    )

    maker_hdr = {"Authorization": f"Bearer {maker_tok.access_token}"}
    checker_hdr = {"Authorization": f"Bearer {checker_tok.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tok.access_token}"}

    # Customer cannot submit governance proposal
    assert (
        client.post(
            "/api/v1/governance/requests",
            headers=cust_hdr,
            json={
                "action_type": "merchant_suspension",
                "target_resource_type": "merchant",
                "target_resource_id": "mrc_1",
                "justification": "Unauthorized probe",
            },
        ).status_code
        == 403
    )

    # Maker proposes merchant suspension
    prop = client.post(
        "/api/v1/governance/requests",
        headers=maker_hdr,
        json={
            "action_type": "merchant_suspension",
            "target_resource_type": "merchant",
            "target_resource_id": "mrc_high_risk_99",
            "payload": {"reason_code": "aml_flag"},
            "justification": "Suspend merchant following AML watchlist hit",
            "required_approvals": 1,
        },
    )
    assert prop.status_code == 201
    req_ref = prop.json()["data"]["request_reference"]

    # Maker cannot self-approve own proposal via HTTP -> 403
    assert (
        client.post(
            f"/api/v1/governance/requests/{req_ref}/vote",
            headers=maker_hdr,
            json={"decision": "approve", "notes": "Self-approve attempt"},
        ).status_code
        == 403
    )

    # Execute before approval rejected -> 409
    assert (
        client.post(
            f"/api/v1/governance/requests/{req_ref}/execute",
            headers=maker_hdr,
        ).status_code
        == 409
    )

    # Checker approves -> Maker executes
    approved = client.post(
        f"/api/v1/governance/requests/{req_ref}/vote",
        headers=checker_hdr,
        json={"decision": "approve", "notes": "AML evidence confirmed"},
    )
    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == ApprovalStatus.APPROVED.value

    executed = client.post(
        f"/api/v1/governance/requests/{req_ref}/execute",
        headers=maker_hdr,
    )
    assert executed.status_code == 200
    assert executed.json()["data"]["status"] == ApprovalStatus.EXECUTED.value

    # Cancel flow on a second proposal
    prop2 = client.post(
        "/api/v1/governance/requests",
        headers=maker_hdr,
        json={
            "action_type": "wallet_limit_override",
            "target_resource_type": "wallet",
            "target_resource_id": "wal_01",
            "justification": "Temporary limit increase",
        },
    ).json()["data"]
    assert (
        client.post(
            f"/api/v1/governance/requests/{prop2['request_reference']}/cancel",
            headers=checker_hdr,
        ).status_code
        == 403
    )
    cancelled = client.post(
        f"/api/v1/governance/requests/{prop2['request_reference']}/cancel",
        headers=maker_hdr,
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == ApprovalStatus.CANCELLED.value
