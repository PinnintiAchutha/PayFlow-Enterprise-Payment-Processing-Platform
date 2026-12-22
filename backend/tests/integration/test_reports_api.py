"""Integration tests for Reporting & Analytics REST endpoints and CSV/PDF exports."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_reports_api_endpoints_and_pdf_csv_downloads(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Admins and merchants view scoped analytics; PDF and CSV report downloads succeed."""
    auth = AuthService(db_session, settings=test_settings)

    admin_user, admin_tokens = auth.register_user(
        RegisterRequest(
            email="rep_admin@example.com",
            username="rep_admin",
            password="AdminPass!2026",
            full_name="Report Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin_user.id,
        role_name=UserRole.ADMIN,
        actor_id=admin_user.id,
    )

    merch_owner, merch_tokens = auth.register_user(
        RegisterRequest(
            email="rep_merch@example.com",
            username="rep_merch",
            password="MerchantPass!2026",
            full_name="Report Merchant",
        )
    )
    auth.assign_role(
        target_user_id=merch_owner.id,
        role_name=UserRole.MERCHANT,
        actor_id=admin_user.id,
    )

    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="rep_cust@example.com",
            username="rep_cust",
            password="CustomerPass!2026",
            full_name="Report Customer",
        )
    )

    merchant = Merchant(
        owner_user_id=merch_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Analytics Goods",
        legal_name="Analytics Goods LLC",
        registration_number=f"REG-{generate_reference('rp')}",
        business_category="retail",
        support_email="analytics@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    merch_headers = {"Authorization": f"Bearer {merch_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Generate live payment + partial refund data
    pay_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "220.00",
            "currency": "USD",
            "payment_method": "simulated_card",
            "simulated_token": "tok_visa_4242",
        },
        headers=cust_headers,
    )
    assert pay_res.status_code == 201
    pay_id = pay_res.json()["data"]["id"]

    ref_res = client.post(
        "/api/v1/refunds",
        json={"payment_id": pay_id, "amount": "20.00", "reason": "Analytics sample refund"},
        headers=merch_headers,
    )
    assert ref_res.status_code == 201

    # Customers lack reports:read permission
    assert client.get("/api/v1/reports/daily", headers=cust_headers).status_code == 403

    daily = client.get("/api/v1/reports/daily", headers=merch_headers)
    assert daily.status_code == 200
    assert Decimal(daily.json()["data"]["total_gross_volume"]) == Decimal("220.00")

    monthly = client.get("/api/v1/reports/monthly?months=3", headers=admin_headers)
    assert monthly.status_code == 200
    assert len(monthly.json()["data"]["monthly_series"]) == 3

    merch_perf = client.get("/api/v1/reports/merchants", headers=admin_headers)
    assert merch_perf.status_code == 200
    assert merch_perf.json()["data"]["merchants"][0]["business_name"] == "Analytics Goods"

    ref_ana = client.get("/api/v1/reports/refunds", headers=merch_headers)
    assert ref_ana.status_code == 200
    assert Decimal(ref_ana.json()["data"]["total_refund_amount"]) == Decimal("20.00")

    funnel = client.get("/api/v1/reports/success-rate", headers=admin_headers)
    assert funnel.status_code == 200
    assert Decimal(funnel.json()["data"]["overall_success_rate_percent"]) == Decimal("100.00")

    pdf_exp = client.get("/api/v1/reports/summary/export?format=pdf", headers=merch_headers)
    assert pdf_exp.status_code == 200
    assert pdf_exp.headers["content-type"] == "application/pdf"
    assert pdf_exp.content.startswith(b"%PDF-")

    csv_exp = client.get("/api/v1/reports/merchants/export?format=csv", headers=admin_headers)
    assert csv_exp.status_code == 200
    assert "Analytics Goods" in csv_exp.text
