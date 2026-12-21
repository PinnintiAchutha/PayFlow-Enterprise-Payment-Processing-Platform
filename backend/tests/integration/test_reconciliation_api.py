"""Integration tests for Reconciliation API endpoints and discrepancy resolution."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, ReconciliationStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_reconciliation_api_run_discrepancy_and_resolution(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Finance operator runs reconciliation, flags mismatches, and resolves them cleanly."""
    auth = AuthService(db_session, settings=test_settings)

    fin_user, fin_tokens = auth.register_user(
        RegisterRequest(
            email="recon_fin@example.com",
            username="recon_fin",
            password="FinancePass!2026",
            full_name="Finance Recon",
        )
    )
    auth.assign_role(
        target_user_id=fin_user.id,
        role_name=UserRole.FINANCE_OPERATOR,
        actor_id=fin_user.id,
    )

    merch_owner, _ = auth.register_user(
        RegisterRequest(
            email="recon_merch@example.com",
            username="recon_merch",
            password="MerchantPass!2026",
            full_name="Merchant Owner",
        )
    )
    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="recon_cust@example.com",
            username="recon_cust",
            password="CustomerPass!2026",
            full_name="Customer Recon",
        )
    )

    merchant = Merchant(
        owner_user_id=merch_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Recon Shop",
        legal_name="Recon Shop LLC",
        registration_number=f"REG-{generate_reference('rc')}",
        business_category="retail",
        support_email="reconshop@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    fin_headers = {"Authorization": f"Bearer {fin_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Process a live payment via API
    pay_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "150.00",
            "currency": "USD",
            "payment_method": "simulated_card",
            "simulated_token": "tok_visa_4242",
        },
        headers=cust_headers,
    )
    assert pay_res.status_code == 201
    pay_ref = pay_res.json()["data"]["payment_reference"]

    # Customer cannot access reconciliation
    assert client.get("/api/v1/reconciliation/batches", headers=cust_headers).status_code == 403

    now = datetime.now(UTC)
    period_start = (now - timedelta(hours=1)).isoformat()
    period_end = (now + timedelta(minutes=10)).isoformat()

    # Run with discrepancy (gateway reports $145.00 instead of $150.00)
    run_res = client.post(
        "/api/v1/reconciliation/run",
        json={
            "period_start": period_start,
            "period_end": period_end,
            "gateway_records": [
                {
                    "payment_reference": pay_ref,
                    "gateway_amount": "145.00",
                    "gateway_status": "completed",
                }
            ],
        },
        headers=fin_headers,
    )
    assert run_res.status_code == 201
    batch = run_res.json()["data"]
    assert batch["status"] == ReconciliationStatus.DISCREPANCY.value
    assert batch["discrepancy_count"] == 1
    record_id = batch["records"][0]["id"]
    assert batch["records"][0]["discrepancy_type"] == "amount_mismatch"

    # List discrepancies
    recs_res = client.get(
        f"/api/v1/reconciliation/records?batch_id={batch['id']}&status=discrepancy",
        headers=fin_headers,
    )
    assert recs_res.status_code == 200
    assert len(recs_res.json()["items"]) == 1

    # Resolve discrepancy -> promotes batch to resolved
    res_out = client.post(
        f"/api/v1/reconciliation/records/{record_id}/resolve",
        json={"resolution_notes": "Fee withholding confirmed by processor statement."},
        headers=fin_headers,
    )
    assert res_out.status_code == 200
    assert res_out.json()["data"]["status"] == ReconciliationStatus.RESOLVED.value

    batch_detail = client.get(
        f"/api/v1/reconciliation/batches/{batch['id']}", headers=fin_headers
    )
    assert batch_detail.status_code == 200
    assert batch_detail.json()["data"]["status"] == ReconciliationStatus.RESOLVED.value

    summary = client.get("/api/v1/reconciliation/summary", headers=fin_headers)
    assert summary.status_code == 200
    assert summary.json()["data"]["resolved_batches"] == 1
    assert Decimal(summary.json()["data"]["match_rate_percent"]) == Decimal("0.00")
