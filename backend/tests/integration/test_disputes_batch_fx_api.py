"""Integration tests for Disputes, Bulk CSV Payment Batch, and FX Quote REST endpoints."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.disputes import reset_disputes_for_tests
from app.core.config import Settings
from app.core.constants import Currency, UserRole
from app.core.seeder import EnterpriseSeeder
from app.merchants.service import MerchantService
from app.schemas.auth import RegisterRequest
from app.schemas.users_merchants import (
    MerchantRegisterRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
)
from app.services.auth_service import AuthService


def test_disputes_batch_csv_and_fx_quote_workflows(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify dispute lifecycle, tenant isolation, CSV batch execution, and FX quotes."""
    reset_disputes_for_tests()
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()

    auth = AuthService(db_session, settings=test_settings)
    admin, admin_tokens = auth.register_user(
        RegisterRequest(
            email="disp_admin@example.com",
            username="disp_admin",
            password="AdminPass!2026",
            full_name="Dispute Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    risk, risk_tokens = auth.register_user(
        RegisterRequest(
            email="disp_risk@example.com",
            username="disp_risk",
            password="RiskPass!2026",
            full_name="Risk Analyst",
        )
    )
    auth.assign_role(target_user_id=risk.id, role_name=UserRole.RISK_ANALYST, actor_id=admin.id)

    merch_owner, merch_tokens = auth.register_user(
        RegisterRequest(
            email="disp_merch@example.com",
            username="disp_merch",
            password="MerchPass!2026",
            full_name="Merchant Owner",
        )
    )
    auth.assign_role(
        target_user_id=merch_owner.id, role_name=UserRole.MERCHANT, actor_id=admin.id
    )

    other_merch, other_merch_tokens = auth.register_user(
        RegisterRequest(
            email="disp_other@example.com",
            username="disp_other",
            password="MerchPass!2026",
            full_name="Other Merchant",
        )
    )
    auth.assign_role(
        target_user_id=other_merch.id, role_name=UserRole.MERCHANT, actor_id=admin.id
    )

    cust, cust_tokens = auth.register_user(
        RegisterRequest(
            email="disp_cust@example.com",
            username="disp_cust",
            password="CustPass!2026",
            full_name="Dispute Customer",
        )
    )

    merchant_svc = MerchantService(db_session)
    merchant = merchant_svc.register_merchant(
        merch_owner.id,
        MerchantRegisterRequest(
            business_name="Dispute Test Co",
            legal_name="Dispute Test LLC",
            registration_number="REG-DISP-2026",
            business_category="saas",
            support_email="support@disputetest.example.com",
            country_code="US",
            settlement_currency=Currency.USD,
        ),
    )
    merchant_svc.submit_for_verification(
        merchant.id,
        MerchantVerificationSubmitRequest(notes="Ready for review"),
        actor_id=merch_owner.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    merchant_svc.review_verification(
        merchant.id,
        MerchantVerificationDecisionRequest(decision="approve", notes="KYB verified"),
        reviewer_id=admin.id,
    )

    admin_hdr = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    risk_hdr = {"Authorization": f"Bearer {risk_tokens.access_token}"}
    merch_hdr = {"Authorization": f"Bearer {merch_tokens.access_token}"}
    other_merch_hdr = {"Authorization": f"Bearer {other_merch_tokens.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # 1. FX Conversion Quote API (USD -> JPY, float rejected with 422)
    bad_fx = client.post(
        "/api/v1/payments/fx-quote",
        headers=cust_hdr,
        json={"amount": 100.5, "source_currency": "USD", "target_currency": "JPY"},
    )
    assert bad_fx.status_code == 422

    fx_res = client.post(
        "/api/v1/payments/fx-quote",
        headers=cust_hdr,
        json={
            "amount": "100.00",
            "source_currency": "USD",
            "target_currency": "JPY",
            "spread_bps": 50,
        },
    )
    assert fx_res.status_code == 200
    fx_data = fx_res.json()["data"]
    assert Decimal(fx_data["net_converted_amount"]) > Decimal("0")
    assert "." not in fx_data["net_converted_amount"]  # JPY has 0 minor-unit decimals

    # 2. Bulk Payment CSV Batch: customer forbidden, admin runs dry_run + live batch
    csv_body = (
        "customer_user_id,merchant_id,amount,currency,payment_method,description\n"
        f"{cust.id},{merchant.id},55.00,USD,simulated_card,Batch row 1\n"
        f"{cust.id},{merchant.id},-10.00,USD,simulated_card,Invalid negative\n"
        f"{cust.id},{merchant.id},45.00,USD,simulated_card,Batch row 3\n"
    )
    assert (
        client.post(
            "/api/v1/payments/batch",
            headers=cust_hdr,
            json={"raw_csv": csv_body, "dry_run": True},
        ).status_code
        == 403
    )

    dry_res = client.post(
        "/api/v1/payments/batch",
        headers=admin_hdr,
        json={"raw_csv": csv_body, "dry_run": True},
    )
    assert dry_res.status_code == 200
    assert dry_res.json()["data"]["valid_rows"] == 2
    assert dry_res.json()["data"]["failed_count"] == 1

    live_res = client.post(
        "/api/v1/payments/batch",
        headers=admin_hdr,
        json={"raw_csv": csv_body, "dry_run": False},
    )
    assert live_res.status_code == 200
    live_data = live_res.json()["data"]
    assert live_data["succeeded_count"] == 2
    assert live_data["failed_count"] == 1
    first_payment_ref = live_data["row_outcomes"][0]["payment_reference"]
    assert first_payment_ref is not None

    # 3. Dispute open -> wrong merchant blocked -> owning merchant submits evidence -> WON
    assert (
        client.post(
            "/api/v1/disputes",
            headers=cust_hdr,
            json={
                "payment_reference": first_payment_ref,
                "disputed_amount": "55.00",
                "reason_code": "product_not_received",
            },
        ).status_code
        == 403
    )

    open_res = client.post(
        "/api/v1/disputes",
        headers=risk_hdr,
        json={
            "payment_reference": first_payment_ref,
            "disputed_amount": "55.00",
            "reason_code": "product_not_received",
        },
    )
    assert open_res.status_code == 201
    dsp_ref = open_res.json()["data"]["dispute_reference"]

    # Another merchant cannot submit evidence on this merchant's dispute
    assert (
        client.post(
            f"/api/v1/disputes/{dsp_ref}/evidence",
            headers=other_merch_hdr,
            json={"evidence_type": "delivery_proof", "summary": "Spoofed attempt"},
        ).status_code
        == 403
    )

    ev_res = client.post(
        f"/api/v1/disputes/{dsp_ref}/evidence",
        headers=merch_hdr,
        json={
            "evidence_type": "delivery_proof",
            "summary": "Carrier POD signed by recipient on 2026-06-02.",
        },
    )
    assert ev_res.status_code == 200
    assert ev_res.json()["data"]["status"] == "evidence_submitted"
    assert len(ev_res.json()["data"]["evidence_items"]) == 1

    resolve_res = client.post(
        f"/api/v1/disputes/{dsp_ref}/resolve",
        headers=risk_hdr,
        json={"outcome": "won", "notes": "Verified delivery signature."},
    )
    assert resolve_res.status_code == 200
    assert resolve_res.json()["data"]["status"] == "won"
    assert Decimal(resolve_res.json()["data"]["dispute_fee"]) == Decimal("0.00")

    ratio_res = client.get(
        f"/api/v1/disputes/merchants/{merchant.id}/ratio",
        headers=merch_hdr,
    )
    assert ratio_res.status_code == 200
    ratio = ratio_res.json()["data"]
    assert ratio["total_captured_payments"] == 2
    assert ratio["total_disputes"] == 1
    assert ratio["won_disputes"] == 1
    assert ratio["monitoring_threshold_exceeded"] is True

    # Other merchant blocked from inspecting another merchant's ratio
    assert (
        client.get(
            f"/api/v1/disputes/merchants/{merchant.id}/ratio",
            headers=other_merch_hdr,
        ).status_code
        == 403
    )
