"""Comprehensive HTTP boundary, 404 missing-resource & 422 schema contract suite."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.core.seeder import EnterpriseSeeder
from app.schemas.auth import LoginRequest, RegisterRequest
from app.services.auth_service import AuthService

MISSING_UUID = "00000000-0000-0000-0000-000000000000"


def _super_admin_headers(db_session: Session, test_settings: Settings) -> dict[str, str]:
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    sa, tok = auth.register_user(
        RegisterRequest(
            email="contract_sa@example.com",
            username="contract_sa",
            password="SuperPass!2026",
            full_name="Contract SuperAdmin",
        )
    )
    auth.assign_role(target_user_id=sa.id, role_name=UserRole.SUPER_ADMIN, actor_id=sa.id)
    _, fresh_tok = auth.login(
        LoginRequest(email_or_username="contract_sa", password="SuperPass!2026")
    )
    return {"Authorization": f"Bearer {fresh_tok.access_token}"}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", f"/api/v1/merchants/{MISSING_UUID}"),
        ("GET", f"/api/v1/payments/{MISSING_UUID}"),
        ("GET", f"/api/v1/transactions/{MISSING_UUID}"),
        ("GET", f"/api/v1/refunds/{MISSING_UUID}"),
        ("GET", f"/api/v1/wallets/{MISSING_UUID}"),
        ("GET", f"/api/v1/fraud/alerts/{MISSING_UUID}"),
        ("GET", f"/api/v1/settlements/{MISSING_UUID}"),
        ("GET", f"/api/v1/reconciliation/batches/{MISSING_UUID}"),
        ("GET", "/api/v1/escrow/split-orders/esc_missing_999"),
        ("POST", "/api/v1/webhooks/dlq/whd_missing_999/replay"),
        ("POST", "/api/v1/payment-links/plink_missing_999/deactivate"),
        ("POST", "/api/v1/governance/requests/dcr_missing_999/cancel"),
    ],
)
def test_nonexistent_resource_routes_return_404_envelope(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    method: str,
    path: str,
) -> None:
    """Confirm every resource lookup endpoint returns structured 404 NOT_FOUND envelope."""
    hdr = _super_admin_headers(db_session, test_settings)
    res = client.request(method, path, headers=hdr)
    assert res.status_code == 404
    body = res.json()
    assert body["success"] is False
    assert body["error"]["error_code"] == "RESOURCE_NOT_FOUND"
    assert res.headers.get("X-PayFlow-API-Version") == "v1"


@pytest.mark.parametrize(
    ("path", "payload"),
    [
        (
            "/api/v1/payments",
            {
                "merchant_id": MISSING_UUID,
                "amount": 15.25,
                "currency": "USD",
            },
        ),
        (
            "/api/v1/payments/fx-quote",
            {
                "amount": 10.5,
                "source_currency": "USD",
                "target_currency": "EUR",
            },
        ),
        (
            "/api/v1/refunds",
            {
                "payment_id": MISSING_UUID,
                "amount": 5.5,
                "reason": "Float rejection probe",
            },
        ),
        (
            "/api/v1/wallets",
            {
                "currency": "USD",
                "daily_limit": 500.5,
                "monthly_limit": "1000.00",
            },
        ),
        (
            "/api/v1/wallets/transfer",
            {
                "source_wallet_id": MISSING_UUID,
                "destination_wallet_id": MISSING_UUID,
                "amount": 9.99,
            },
        ),
        (
            "/api/v1/disputes",
            {
                "payment_reference": "pay_mock_123",
                "disputed_amount": 42.42,
                "reason_code": "fraudulent_activity",
            },
        ),
        (
            "/api/v1/escrow/split-orders",
            {
                "payment_reference": "pay_esc_mock",
                "gross_amount": 75.5,
                "currency": "USD",
                "splits": [
                    {
                        "recipient_merchant_id": "mrc_1",
                        "role": "seller",
                        "weight_bps": 10000,
                    }
                ],
            },
        ),
        (
            "/api/v1/payment-links",
            {
                "merchant_id": MISSING_UUID,
                "title": "Float Link",
                "amount": 19.95,
                "currency": "USD",
            },
        ),
    ],
)
def test_monetary_endpoints_reject_json_float_literals_with_422(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    path: str,
    payload: dict[str, object],
) -> None:
    """Reject raw IEEE floats cleanly across every financial mutation endpoint."""
    hdr = _super_admin_headers(db_session, test_settings)
    res = client.post(path, headers=hdr, json=payload)
    assert res.status_code == 422, f"{path} accepted float payload unexpectedly: {res.text}"


@pytest.mark.parametrize(
    "list_path",
    [
        "/api/v1/payments?page=0&page_size=20",
        "/api/v1/payments?page=1&page_size=500",
        "/api/v1/transactions?page=0",
        "/api/v1/refunds?page_size=999",
        "/api/v1/fraud/alerts?min_score=200",
        "/api/v1/settlements?page=0",
        "/api/v1/reconciliation/batches?page_size=0",
        "/api/v1/audit/logs?page=-1",
        "/api/v1/reports/monthly?months=0",
        "/api/v1/reports/monthly?months=99",
    ],
)
def test_pagination_and_query_parameter_bounds_return_422(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    list_path: str,
) -> None:
    """Enforce pagination page>=1, page_size<=100, and query boundary validation."""
    hdr = _super_admin_headers(db_session, test_settings)
    res = client.get(list_path, headers=hdr)
    assert res.status_code == 422


def test_transaction_adjustment_export_formats_and_health_envelopes(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Exercise transaction creation/export JSON+CSV and system health/readiness contracts."""
    hdr = _super_admin_headers(db_session, test_settings)

    h1 = client.get("/health")
    h2 = client.get("/api/v1/health")
    r1 = client.get("/ready")
    assert h1.status_code == 200 and h1.json()["data"]["status"] == "healthy"
    assert h1.json()["data"]["database"] == "connected"
    assert h2.status_code == 200
    assert r1.status_code == 200 and r1.json()["data"]["ready"] == "true"

    # Admin creates manual adjustment transaction -> update status -> export JSON & CSV
    created = client.post(
        "/api/v1/transactions",
        headers=hdr,
        json={
            "amount": "125.00",
            "currency": "USD",
            "transaction_type": "adjustment",
            "status": "completed",
            "notes": "Quarterly ledger reconciliation credit",
        },
    )
    assert created.status_code == 201
    tx_id = created.json()["data"]["id"]

    patched = client.patch(
        f"/api/v1/transactions/{tx_id}/status",
        headers=hdr,
        json={"reconciliation_status": "matched", "notes": "Verified against statement"},
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["reconciliation_status"] == "matched"

    exp_json = client.get("/api/v1/transactions/export?format=json", headers=hdr)
    assert exp_json.status_code == 200
    assert len(exp_json.json()) >= 1

    exp_csv = client.get("/api/v1/transactions/export?format=csv", headers=hdr)
    assert exp_csv.status_code == 200
    assert "transaction_reference" in exp_csv.text

    tx_sum = client.get("/api/v1/transactions/summary", headers=hdr)
    assert tx_sum.status_code == 200
    assert tx_sum.json()["data"]["total_count"] >= 1
