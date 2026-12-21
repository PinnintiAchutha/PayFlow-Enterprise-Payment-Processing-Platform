"""Integration edge-case matrix for Refund workflows and Settlement batch state transitions."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, RefundStatus, SettlementStatus, UserRole
from app.core.seeder import EnterpriseSeeder
from app.merchants.service import MerchantService
from app.schemas.auth import RegisterRequest
from app.schemas.users_merchants import (
    MerchantRegisterRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
)
from app.services.auth_service import AuthService


def _provision_refund_settlement_actors(
    db_session: Session, test_settings: Settings
) -> dict[str, object]:
    """Provision admin, finance operator, merchant1, merchant2, customer, and verified merchant."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="rs_admin@example.com",
            username="rs_admin",
            password="AdminPass!2026",
            full_name="RS Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    fin, fin_tok = auth.register_user(
        RegisterRequest(
            email="rs_fin@example.com",
            username="rs_fin",
            password="FinPass!2026",
            full_name="RS Finance",
        )
    )
    auth.assign_role(target_user_id=fin.id, role_name=UserRole.FINANCE_OPERATOR, actor_id=admin.id)

    m1, m1_tok = auth.register_user(
        RegisterRequest(
            email="rs_m1@example.com",
            username="rs_m1",
            password="MerchPass!2026",
            full_name="RS Merchant 1",
        )
    )
    auth.assign_role(target_user_id=m1.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    m2, m2_tok = auth.register_user(
        RegisterRequest(
            email="rs_m2@example.com",
            username="rs_m2",
            password="MerchPass!2026",
            full_name="RS Merchant 2",
        )
    )
    auth.assign_role(target_user_id=m2.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    _, cust_tok = auth.register_user(
        RegisterRequest(
            email="rs_cust@example.com",
            username="rs_cust",
            password="CustPass!2026",
            full_name="RS Customer",
        )
    )

    m_svc = MerchantService(db_session)
    merchant = m_svc.register_merchant(
        m1.id,
        MerchantRegisterRequest(
            business_name="RS Retail Co",
            legal_name="RS Retail LLC",
            registration_number="REG-RS-9001",
            business_category="retail",
            support_email="support@rsretail.example.com",
            country_code="US",
            settlement_currency=Currency.USD,
        ),
    )
    m_svc.submit_for_verification(
        merchant.id,
        MerchantVerificationSubmitRequest(notes="KYB docs ready"),
        actor_id=m1.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    m_svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(decision="approve", notes="Approved"),
        reviewer_id=admin.id,
    )

    return {
        "admin_hdr": {"Authorization": f"Bearer {admin_tok.access_token}"},
        "fin_hdr": {"Authorization": f"Bearer {fin_tok.access_token}"},
        "m1_hdr": {"Authorization": f"Bearer {m1_tok.access_token}"},
        "m2_hdr": {"Authorization": f"Bearer {m2_tok.access_token}"},
        "cust_hdr": {"Authorization": f"Bearer {cust_tok.access_token}"},
        "merchant_id": merchant.id,
    }


def test_cumulative_partial_refunds_review_workflow_and_cap_guards(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify multi-partial refunds, manual review reject/approve, and overpayment rejection."""
    ctx = _provision_refund_settlement_actors(db_session, test_settings)
    fin_hdr = ctx["fin_hdr"]  # type: ignore[assignment]
    m1_hdr = ctx["m1_hdr"]  # type: ignore[assignment]
    cust_hdr = ctx["cust_hdr"]  # type: ignore[assignment]
    merchant_id = ctx["merchant_id"]  # type: ignore[assignment]

    # Create uncaptured auth payment -> refund must be blocked
    uncap = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={
            "merchant_id": merchant_id,
            "amount": "50.00",
            "currency": "USD",
            "auto_capture": False,
        },
    )
    assert uncap.status_code == 201
    assert (
        client.post(
            "/api/v1/refunds",
            headers=cust_hdr,
            json={"payment_id": uncap.json()["data"]["id"], "reason": "Not yet captured"},
        ).status_code
        in (400, 409, 422)
    )

    # Create captured $100.00 payment
    pay = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={"merchant_id": merchant_id, "amount": "100.00", "currency": "USD"},
    )
    assert pay.status_code == 201
    pay_id = pay.json()["data"]["id"]

    # Partial refund #1 ($30.00) -> partially_refunded
    r1 = client.post(
        "/api/v1/refunds",
        headers=m1_hdr,
        json={
            "payment_id": pay_id,
            "amount": "30.00",
            "reason": "Damaged item 1",
            "auto_process": True,
        },
    )
    assert r1.status_code == 201
    assert r1.json()["data"]["status"] == RefundStatus.COMPLETED.value
    assert r1.json()["data"]["is_partial"] is True

    # Partial refund #2 ($45.00) -> $75.00 cumulative
    r2 = client.post(
        "/api/v1/refunds",
        headers=m1_hdr,
        json={
            "payment_id": pay_id,
            "amount": "45.00",
            "reason": "Partial return item 2",
            "auto_process": True,
        },
    )
    assert r2.status_code == 201
    assert r2.json()["data"]["status"] == RefundStatus.COMPLETED.value

    # Exceeding remaining $25.00 cap rejected
    over = client.post(
        "/api/v1/refunds",
        headers=m1_hdr,
        json={
            "payment_id": pay_id,
            "amount": "26.00",
            "reason": "Exceeds remaining balance",
            "auto_process": True,
        },
    )
    assert over.status_code in (400, 409, 422)

    # Manual review request ($25.00) -> rejected by finance operator
    r_req = client.post(
        "/api/v1/refunds",
        headers=cust_hdr,
        json={
            "payment_id": pay_id,
            "amount": "25.00",
            "reason": "Remaining return pending inspection",
            "auto_process": False,
        },
    )
    assert r_req.status_code == 201
    req_id = r_req.json()["data"]["id"]
    assert r_req.json()["data"]["status"] == RefundStatus.REQUESTED.value

    # Customer cannot approve refunds
    assert (
        client.post(
            f"/api/v1/refunds/{req_id}/review",
            headers=cust_hdr,
            json={"decision": "approve"},
        ).status_code
        == 403
    )

    rejected = client.post(
        f"/api/v1/refunds/{req_id}/review",
        headers=fin_hdr,
        json={"decision": "reject", "notes": "Missing return receipt"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["data"]["status"] == RefundStatus.REJECTED.value

    # Submit final exact remainder without amount -> settles remaining $25.00 on approval
    r_final = client.post(
        "/api/v1/refunds",
        headers=cust_hdr,
        json={"payment_id": pay_id, "reason": "Verified return receipt", "auto_process": False},
    )
    assert r_final.status_code == 201
    final_id = r_final.json()["data"]["id"]
    assert Decimal(r_final.json()["data"]["amount"]) == Decimal("25.00")

    approved = client.post(
        f"/api/v1/refunds/{final_id}/review",
        headers=fin_hdr,
        json={"decision": "approve", "notes": "Verified item return"},
    )
    assert approved.status_code == 200
    assert approved.json()["data"]["status"] == RefundStatus.COMPLETED.value

    # Payment is now fully refunded -> any further refund rejected
    p_after = client.get(f"/api/v1/payments/{pay_id}", headers=m1_hdr).json()["data"]
    assert p_after["status"] == "refunded"
    assert Decimal(p_after["refunded_amount"]) == Decimal("100.00")

    post_full = client.post(
        "/api/v1/refunds",
        headers=m1_hdr,
        json={"payment_id": pay_id, "amount": "1.00", "reason": "Extra probe"},
    )
    assert post_full.status_code in (400, 409, 422)

    rep = client.get("/api/v1/refunds/report", headers=fin_hdr).json()["data"]
    assert rep["completed_refunds"] == 3
    assert rep["rejected_refunds"] == 1
    assert Decimal(rep["total_refunded_amount"]) == Decimal("100.00")


def test_settlement_fail_retry_cancel_release_and_tenant_isolation(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Exercise settlement scheduling, failure->retry recovery, cancellation release & isolation."""
    ctx = _provision_refund_settlement_actors(db_session, test_settings)
    admin_hdr = ctx["admin_hdr"]  # type: ignore[assignment]
    fin_hdr = ctx["fin_hdr"]  # type: ignore[assignment]
    m1_hdr = ctx["m1_hdr"]  # type: ignore[assignment]
    m2_hdr = ctx["m2_hdr"]  # type: ignore[assignment]
    cust_hdr = ctx["cust_hdr"]  # type: ignore[assignment]
    merchant_id = ctx["merchant_id"]  # type: ignore[assignment]

    # Empty unsettled queue cannot schedule batch
    assert (
        client.post(
            "/api/v1/settlements/schedule",
            headers=fin_hdr,
            json={"merchant_id": merchant_id, "currency": "USD"},
        ).status_code
        in (400, 409, 422)
    )

    # Process payment ($200) and partial refund ($50) -> net eligible for settlement
    p1 = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={"merchant_id": merchant_id, "amount": "200.00", "currency": "USD"},
    )
    assert p1.status_code == 201
    r1 = client.post(
        "/api/v1/refunds",
        headers=m1_hdr,
        json={"payment_id": p1.json()["data"]["id"], "amount": "50.00", "reason": "Partial adjust"},
    )
    assert r1.status_code == 201

    # Schedule batch S1 -> execute fail -> retry succeeds
    s1_res = client.post(
        "/api/v1/settlements/schedule",
        headers=fin_hdr,
        json={"merchant_id": merchant_id, "currency": "USD"},
    )
    assert s1_res.status_code == 201
    s1 = s1_res.json()["data"]
    s1_id = s1["id"]
    assert Decimal(s1["refund_deductions"]) == Decimal("50.0000")
    assert Decimal(s1["net_payout_amount"]) > Decimal("0")

    # Cross-tenant guard: Merchant 2 cannot inspect Merchant 1 settlement
    assert client.get(f"/api/v1/settlements/{s1_id}", headers=m2_hdr).status_code == 403
    assert client.get(f"/api/v1/settlements/{s1_id}", headers=m1_hdr).status_code == 200

    fail_exec = client.post(
        f"/api/v1/settlements/{s1_id}/execute",
        headers=fin_hdr,
        json={"simulate_outcome": "fail", "failure_reason": "Simulated ACH timeout"},
    )
    assert fail_exec.status_code == 200
    assert fail_exec.json()["data"]["status"] == SettlementStatus.FAILED.value

    retried = client.post(f"/api/v1/settlements/{s1_id}/retry", headers=fin_hdr)
    assert retried.status_code == 200
    assert retried.json()["data"]["status"] == SettlementStatus.SETTLED.value

    # Re-executing settled batch must fail with conflict
    assert (
        client.post(
            f"/api/v1/settlements/{s1_id}/execute",
            headers=fin_hdr,
            json={"simulate_outcome": "success"},
        ).status_code
        in (400, 409)
    )

    # New payment ($80) -> schedule S2 -> cancel releases tx -> schedule S3 settles
    p2 = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={"merchant_id": merchant_id, "amount": "80.00", "currency": "USD"},
    )
    assert p2.status_code == 201

    s2_res = client.post(
        "/api/v1/settlements/schedule",
        headers=fin_hdr,
        json={"merchant_id": merchant_id, "currency": "USD"},
    )
    assert s2_res.status_code == 201
    s2_id = s2_res.json()["data"]["id"]

    cancelled = client.post(
        f"/api/v1/settlements/{s2_id}/cancel",
        headers=fin_hdr,
        json={"reason": "Hold payout pending bank routing verification"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == SettlementStatus.CANCELLED.value

    s3_res = client.post(
        "/api/v1/settlements/schedule",
        headers=fin_hdr,
        json={"merchant_id": merchant_id, "currency": "USD"},
    )
    assert s3_res.status_code == 201
    s3_id = s3_res.json()["data"]["id"]
    assert Decimal(s3_res.json()["data"]["gross_amount"]) == Decimal("80.0000")

    s3_exec = client.post(
        f"/api/v1/settlements/{s3_id}/execute",
        headers=fin_hdr,
        json={"simulate_outcome": "success"},
    )
    assert s3_exec.status_code == 200
    assert s3_exec.json()["data"]["status"] == SettlementStatus.SETTLED.value

    summary = client.get("/api/v1/settlements/summary", headers=fin_hdr).json()["data"]
    assert summary["settled_batches"] == 2
    assert summary["cancelled_batches"] == 1

    inv = client.get(
        "/api/v1/ledger/statements/verify-invariants", headers=admin_hdr
    ).json()["data"]
    assert inv["all_passed"] is True
