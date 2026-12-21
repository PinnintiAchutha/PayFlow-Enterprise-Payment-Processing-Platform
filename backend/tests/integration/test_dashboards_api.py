"""Integration tests for Admin, Merchant, and Customer dashboard REST endpoints."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_dashboards_api_role_isolation_and_live_metrics(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify RBAC isolation and real-time updates across all three role dashboards."""
    auth = AuthService(db_session, settings=test_settings)

    admin_user, admin_tokens = auth.register_user(
        RegisterRequest(
            email="dapi_admin@example.com",
            username="dapi_admin",
            password="AdminPass!2026",
            full_name="Dash Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin_user.id,
        role_name=UserRole.ADMIN,
        actor_id=admin_user.id,
    )

    merch_owner, merch_tokens = auth.register_user(
        RegisterRequest(
            email="dapi_merch@example.com",
            username="dapi_merch",
            password="MerchantPass!2026",
            full_name="Dash Merchant",
        )
    )
    auth.assign_role(
        target_user_id=merch_owner.id,
        role_name=UserRole.MERCHANT,
        actor_id=admin_user.id,
    )

    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="dapi_cust@example.com",
            username="dapi_cust",
            password="CustomerPass!2026",
            full_name="Dash Customer",
        )
    )

    merchant = Merchant(
        owner_user_id=merch_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Dash Store",
        legal_name="Dash Store LLC",
        registration_number=f"REG-{generate_reference('da')}",
        business_category="retail",
        support_email="dash@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    merch_headers = {"Authorization": f"Bearer {merch_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # RBAC checks
    assert client.get("/api/v1/dashboards/admin", headers=cust_headers).status_code == 403
    assert client.get("/api/v1/dashboards/admin", headers=merch_headers).status_code == 403
    assert client.get("/api/v1/dashboards/merchant", headers=cust_headers).status_code == 403

    # Create customer wallet & payment via API
    wal_res = client.post(
        "/api/v1/wallets",
        json={"currency": "USD"},
        headers=cust_headers,
    )
    assert wal_res.status_code == 201
    wallet_id = wal_res.json()["data"]["id"]
    assert (
        client.post(
            f"/api/v1/wallets/{wallet_id}/credit",
            json={"amount": "300.00", "description": "Initial deposit"},
            headers=cust_headers,
        ).status_code
        == 200
    )

    pay_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "120.00",
            "currency": "USD",
            "payment_method": "simulated_card",
            "simulated_token": "tok_visa_4242",
        },
        headers=cust_headers,
    )
    assert pay_res.status_code == 201

    admin_res = client.get("/api/v1/dashboards/admin", headers=admin_headers)
    assert admin_res.status_code == 200
    admin_data = admin_res.json()["data"]
    assert admin_data["total_payments"] == 1
    assert Decimal(admin_data["gross_payment_volume"]) == Decimal("120.00")

    merch_res = client.get("/api/v1/dashboards/merchant", headers=merch_headers)
    assert merch_res.status_code == 200
    merch_data = merch_res.json()["data"]
    assert merch_data["merchant"]["id"] == merchant.id
    assert Decimal(merch_data["gross_sales_volume"]) == Decimal("120.00")
    assert merch_data["unread_notifications"] == 1

    cust_res = client.get("/api/v1/dashboards/customer", headers=cust_headers)
    assert cust_res.status_code == 200
    cust_data = cust_res.json()["data"]
    assert Decimal(cust_data["total_wallet_available_balance"]) == Decimal("300.00")
    assert Decimal(cust_data["total_spent_amount"]) == Decimal("120.00")
    assert cust_data["unread_notifications"] == 1
