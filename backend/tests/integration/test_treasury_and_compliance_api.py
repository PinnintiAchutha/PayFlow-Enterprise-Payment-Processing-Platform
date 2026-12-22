"""Integration tests for statements, invariants, treasury, compliance, and API key endpoints."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.core.seeder import EnterpriseSeeder
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_statements_invariants_treasury_compliance_and_api_key(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify financial statements, invariants, liquidity forecast, KYC screen & X-API-Key."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()

    auth = AuthService(db_session, settings=test_settings)
    admin, admin_tokens = auth.register_user(
        RegisterRequest(
            email="treasury_admin@example.com",
            username="treasury_admin",
            password="AdminPass!2026",
            full_name="Treasury Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    finance, finance_tokens = auth.register_user(
        RegisterRequest(
            email="treasury_fin@example.com",
            username="treasury_fin",
            password="FinPass!2026",
            full_name="Finance Operator",
        )
    )
    auth.assign_role(
        target_user_id=finance.id,
        role_name=UserRole.FINANCE_OPERATOR,
        actor_id=admin.id,
    )

    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="treasury_cust@example.com",
            username="treasury_cust",
            password="CustPass!2026",
            full_name="Regular Customer",
        )
    )

    admin_hdr = {"Authorization": f"Bearer {admin_tokens.access_token}"}
    fin_hdr = {"Authorization": f"Bearer {finance_tokens.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # 1. Financial statements & invariants
    assert (
        client.get("/api/v1/ledger/statements/balance-sheet", headers=cust_hdr).status_code
        == 403
    )

    bs_res = client.get("/api/v1/ledger/statements/balance-sheet?currency=USD", headers=fin_hdr)
    assert bs_res.status_code == 200
    bs = bs_res.json()["data"]
    assert bs["is_balanced"] is True

    is_res = client.get(
        "/api/v1/ledger/statements/income-statement?currency=USD",
        headers=fin_hdr,
    )
    assert is_res.status_code == 200
    assert Decimal(is_res.json()["data"]["net_income"]) >= Decimal("0.00")

    inv_res = client.get("/api/v1/ledger/statements/verify-invariants", headers=fin_hdr)
    assert inv_res.status_code == 200
    inv = inv_res.json()["data"]
    assert inv["all_passed"] is True
    assert inv["violations"] == []

    # 2. Treasury liquidity forecast
    assert (
        client.get("/api/v1/settlements/liquidity-forecast", headers=cust_hdr).status_code == 403
    )
    liq_res = client.get(
        "/api/v1/settlements/liquidity-forecast?reporting_currency=USD&warning_threshold=50000.00",
        headers=fin_hdr,
    )
    assert liq_res.status_code == 200
    liq = liq_res.json()["data"]
    assert Decimal(liq["total_wallet_float_reporting"]) > Decimal("0.00")
    assert liq["currencies_with_exposure"] >= 1

    # 3. Merchant compliance screening
    assert (
        client.post(
            "/api/v1/merchants/compliance-screen",
            headers=cust_hdr,
            json={"legal_name": "Clean Corp", "country_code": "US", "beneficial_owners": []},
        ).status_code
        == 403
    )

    clear_res = client.post(
        "/api/v1/merchants/compliance-screen",
        headers=admin_hdr,
        json={
            "legal_name": "Sunrise Cloud Solutions LLC",
            "country_code": "US",
            "beneficial_owners": [
                {
                    "full_name": "Alice Founder",
                    "ownership_percent": "60.00",
                    "country_code": "US",
                    "is_pep": False,
                }
            ],
        },
    )
    assert clear_res.status_code == 200
    assert clear_res.json()["data"]["decision"] == "clear"

    blocked_res = client.post(
        "/api/v1/merchants/compliance-screen",
        headers=admin_hdr,
        json={
            "legal_name": "Crimson Shadow Syndicate",
            "country_code": "KP",
            "beneficial_owners": [],
        },
    )
    assert blocked_res.status_code == 200
    assert blocked_res.json()["data"]["decision"] == "blocked"
    assert blocked_res.json()["data"]["risk_points"] >= 80

    # 4. Programmatic X-API-Key authentication & scope check
    assert client.get("/api/v1/ops/programmatic/ping").status_code == 401

    limited_key_res = client.post(
        "/api/v1/api-clients",
        headers=admin_hdr,
        json={
            "client_name": "Limited Read Client",
            "scopes": ["payments:read"],
            "rate_limit_per_minute": 100,
        },
    )
    assert limited_key_res.status_code == 201
    limited_key = limited_key_res.json()["data"]["raw_api_key"]
    assert (
        client.get(
            "/api/v1/ops/programmatic/ping",
            headers={"X-API-Key": limited_key},
        ).status_code
        == 403
    )

    full_key_res = client.post(
        "/api/v1/api-clients",
        headers=admin_hdr,
        json={
            "client_name": "Telemetry Key",
            "scopes": ["reports:read"],
            "rate_limit_per_minute": 120,
        },
    )
    assert full_key_res.status_code == 201
    full_key = full_key_res.json()["data"]["raw_api_key"]
    ping_res = client.get(
        "/api/v1/ops/programmatic/ping",
        headers={"X-API-Key": full_key},
    )
    assert ping_res.status_code == 200
    assert ping_res.json()["data"]["client_name"] == "Telemetry Key"
