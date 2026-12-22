"""Integration tests for Fraud API endpoints and automatic PaymentService risk hook."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import FraudAlertStatus, MerchantStatus, PaymentStatus, UserRole
from app.core.identifiers import generate_reference
from app.models.payments_wallets import Payment
from app.models.users_merchants import Customer, Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_fraud_api_blocking_review_and_investigation_workflow(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """High-risk payments trigger fraud blocks/alerts and analysts can resolve them via API."""
    auth = AuthService(db_session, settings=test_settings)

    analyst_user, analyst_tokens = auth.register_user(
        RegisterRequest(
            email="fraud_analyst@example.com",
            username="fraud_analyst",
            password="AnalystPass!2026",
            full_name="Fraud Analyst",
        )
    )
    auth.assign_role(
        target_user_id=analyst_user.id,
        role_name=UserRole.RISK_ANALYST,
        actor_id=analyst_user.id,
    )

    merchant_owner, _ = auth.register_user(
        RegisterRequest(
            email="fraud_merch@example.com",
            username="fraud_merch",
            password="MerchantPass!2026",
            full_name="Merchant Owner",
        )
    )
    customer_user, cust_tokens = auth.register_user(
        RegisterRequest(
            email="fraud_cust@example.com",
            username="fraud_cust",
            password="CustomerPass!2026",
            full_name="Customer User",
        )
    )
    customer_user.created_at = datetime.now(UTC) - timedelta(hours=3)
    db_session.add(
        Customer(
            user_id=customer_user.id,
            customer_code=generate_reference("cus"),
            country_code="GB",
        )
    )
    merchant = Merchant(
        owner_user_id=merchant_owner.id,
        merchant_code=generate_reference("mrc"),
        business_name="High Risk Digital Hub",
        legal_name="High Risk Digital Hub LLC",
        registration_number=f"REG-{generate_reference('rg')}",
        business_category="gaming",
        support_email="risk@example.com",
        country_code="US",
        status=MerchantStatus.VERIFIED.value,
    )
    db_session.add(merchant)
    db_session.flush()

    # Seed 3 recent failed attempts for repeated decline burst rule
    for _ in range(3):
        db_session.add(
            Payment(
                payment_reference=generate_reference("pay"),
                merchant_id=merchant.id,
                customer_user_id=customer_user.id,
                amount=Decimal("50.00"),
                currency="USD",
                status=PaymentStatus.FAILED.value,
            )
        )
    db_session.commit()

    analyst_headers = {"Authorization": f"Bearer {analyst_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Customer cannot access analyst fraud queue
    assert client.get("/api/v1/fraud/alerts", headers=cust_headers).status_code == 403

    # Analyst evaluates dry-run risk without persisting
    eval_res = client.post(
        "/api/v1/fraud/evaluate",
        json={
            "amount": "1500.00",
            "currency": "USD",
            "merchant_id": merchant.id,
            "customer_user_id": customer_user.id,
            "persist_alert": False,
        },
        headers=analyst_headers,
    )
    assert eval_res.status_code == 200
    assert eval_res.json()["data"]["recommended_action"] == "block"
    assert eval_res.json()["data"]["alert"] is None

    # Customer initiates high-risk payment -> blocked with 403 FRAUD_BLOCKED and persisted alert
    pay_res = client.post(
        "/api/v1/payments",
        json={
            "merchant_id": merchant.id,
            "amount": "1500.00",
            "currency": "USD",
            "payment_method": "simulated_card",
            "simulated_token": "tok_visa_4242",
        },
        headers=cust_headers,
    )
    assert pay_res.status_code == 403
    assert pay_res.json()["error"]["error_code"] == "FRAUD_BLOCKED"

    # Analyst lists alerts -> finds escalated alert created by PaymentService hook
    alerts_res = client.get("/api/v1/fraud/alerts", headers=analyst_headers)
    assert alerts_res.status_code == 200
    items = alerts_res.json()["items"]
    assert len(items) == 1
    alert_id = items[0]["id"]
    assert items[0]["status"] == FraudAlertStatus.ESCALATED.value

    # Assign alert to analyst
    assign_res = client.post(
        f"/api/v1/fraud/alerts/{alert_id}/assign",
        json={"analyst_user_id": analyst_user.id, "notes": "Reviewing blocked attempt."},
        headers=analyst_headers,
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["data"]["assigned_analyst_id"] == analyst_user.id

    # Transition to confirmed_fraud
    trans_res = client.post(
        f"/api/v1/fraud/alerts/{alert_id}/transition",
        json={
            "target_status": FraudAlertStatus.CONFIRMED_FRAUD.value,
            "resolution_notes": "Confirmed cross-border card testing burst.",
        },
        headers=analyst_headers,
    )
    assert trans_res.status_code == 200
    assert trans_res.json()["data"]["status"] == FraudAlertStatus.CONFIRMED_FRAUD.value

    # Verify detail & summary report
    detail_res = client.get(f"/api/v1/fraud/alerts/{alert_id}", headers=analyst_headers)
    assert detail_res.status_code == 200
    assert len(detail_res.json()["data"]["triggered_rules"]) >= 3

    report_res = client.get(
        f"/api/v1/fraud/report?merchant_id={merchant.id}", headers=analyst_headers
    )
    assert report_res.status_code == 200
    report = report_res.json()["data"]
    assert report["total_alerts"] == 1
    assert report["confirmed_fraud_alerts"] == 1
