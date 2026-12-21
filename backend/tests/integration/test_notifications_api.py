"""Integration tests for Notification REST API endpoints and event dispatch hooks."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import MerchantStatus, NotificationStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_notifications_api_triggered_by_payment_and_lifecycle(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Payment emits customer + merchant notifications; users read/archive only their own."""
    auth = AuthService(db_session, settings=test_settings)

    admin_user, admin_tokens = auth.register_user(
        RegisterRequest(
            email="nt_admin@example.com",
            username="nt_admin",
            password="AdminPass!2026",
            full_name="Notification Admin",
        )
    )
    auth.assign_role(
        target_user_id=admin_user.id,
        role_name=UserRole.ADMIN,
        actor_id=admin_user.id,
    )

    merch_owner, merch_tokens = auth.register_user(
        RegisterRequest(
            email="nt_merch@example.com",
            username="nt_merch",
            password="MerchantPass!2026",
            full_name="Notify Merchant",
        )
    )
    auth.assign_role(
        target_user_id=merch_owner.id,
        role_name=UserRole.MERCHANT,
        actor_id=admin_user.id,
    )

    cust_user, cust_tokens = auth.register_user(
        RegisterRequest(
            email="nt_cust@example.com",
            username="nt_cust",
            password="CustomerPass!2026",
            full_name="Notify Customer",
        )
    )

    merchant = Merchant(
        owner_user_id=merch_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="Alert Store",
        legal_name="Alert Store LLC",
        registration_number=f"REG-{generate_reference('nt')}",
        business_category="retail",
        support_email="alerts@example.com",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.commit()

    admin_headers = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    merch_headers = {"Authorization": f"Bearer {merch_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Initiate payment -> generates unread notification for both customer and merchant
    pay_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "85.00",
            "currency": "USD",
            "payment_method": "simulated_card",
            "simulated_token": "tok_visa_4242",
        },
        headers=cust_headers,
    )
    assert pay_res.status_code == 201

    cust_badge = client.get("/api/v1/notifications/unread-count", headers=cust_headers)
    assert cust_badge.status_code == 200
    assert cust_badge.json()["data"]["unread_count"] == 1

    merch_list = client.get("/api/v1/notifications", headers=merch_headers)
    assert merch_list.status_code == 200
    assert len(merch_list.json()["items"]) == 1
    merch_notif_id = merch_list.json()["items"][0]["id"]
    assert merch_list.json()["items"][0]["title"] == "Payment Received"

    # Cross-user protection: customer cannot mark merchant notification read
    assert (
        client.post(
            f"/api/v1/notifications/{merch_notif_id}/read", headers=cust_headers
        ).status_code
        == 403
    )

    # Merchant marks notification read then archives it
    read_res = client.post(
        f"/api/v1/notifications/{merch_notif_id}/read", headers=merch_headers
    )
    assert read_res.status_code == 200
    assert read_res.json()["data"]["status"] == NotificationStatus.READ.value

    arch_res = client.post(
        f"/api/v1/notifications/{merch_notif_id}/archive", headers=merch_headers
    )
    assert arch_res.status_code == 200
    assert arch_res.json()["data"]["status"] == NotificationStatus.ARCHIVED.value

    # Admin broadcasts custom notification to customer; customer marks all read
    send_res = client.post(
        "/api/v1/notifications/send",
        json={
            "user_id": cust_user.id,
            "category": "maintenance",
            "title": "Scheduled Maintenance",
            "message": "Planned gateway window at 02:00 UTC.",
        },
        headers=admin_headers,
    )
    assert send_res.status_code == 201

    cust_badge2 = client.get("/api/v1/notifications/unread-count", headers=cust_headers)
    assert cust_badge2.json()["data"]["unread_count"] == 2

    read_all = client.post("/api/v1/notifications/read-all", headers=cust_headers)
    assert read_all.status_code == 200
    assert read_all.json()["data"]["updated_count"] == 2
