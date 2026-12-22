"""Full-stack enterprise domain regression tests across analytics, FX wallets & RBAC."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.risk_analytics import reset_risk_analytics_state
from app.core.config import Settings
from app.core.constants import Currency, UserRole
from app.core.seeder import EnterpriseSeeder
from app.schemas.auth import LoginRequest, RegisterRequest
from app.schemas.wallets import WalletCreateRequest, WalletOperationRequest
from app.services.auth_service import AuthService
from app.wallets.service import WalletService


def _user_headers(
    db_session: Session,
    test_settings: Settings,
    *,
    username: str,
    role: UserRole,
) -> tuple[str, dict[str, str]]:
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    user, _ = auth.register_user(
        RegisterRequest(
            email=f"{username}@example.com",
            username=username,
            password="Regression!2026",
            full_name=f"User {username}",
        )
    )
    if role != UserRole.CUSTOMER:
        auth.assign_role(target_user_id=user.id, role_name=role, actor_id=user.id)
    _, fresh_tok = auth.login(
        LoginRequest(email_or_username=username, password="Regression!2026")
    )
    return user.id, {"Authorization": f"Bearer {fresh_tok.access_token}"}


def test_risk_analytics_and_underwriting_api_matrix(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Verify settlement aging, chargeback monitoring, underwriting APIs & RBAC denial."""
    reset_risk_analytics_state()
    _, admin_hdr = _user_headers(
        db_session, test_settings, username="reg_admin", role=UserRole.SUPER_ADMIN
    )
    _, cust_hdr = _user_headers(
        db_session, test_settings, username="reg_cust", role=UserRole.CUSTOMER
    )

    # Customer cannot score merchant underwriting (requires MERCHANTS_VERIFY)
    denied = client.post(
        "/api/v1/merchants/underwriting-score",
        headers=cust_hdr,
        json={
            "merchant_id": "mrc_demo",
            "mcc_code": "5734",
            "months_in_operation": 24,
            "projected_monthly_volume": "50000.00",
            "average_ticket_amount": "150.00",
        },
    )
    assert denied.status_code == 403

    # Reject raw floats across new analytics endpoints
    bad_float = client.post(
        "/api/v1/merchants/underwriting-score",
        headers=admin_hdr,
        json={
            "merchant_id": "mrc_demo",
            "mcc_code": "5734",
            "months_in_operation": 24,
            "projected_monthly_volume": 50000.5,
            "average_ticket_amount": "150.00",
        },
    )
    assert bad_float.status_code == 422

    # Valid settlement aging API run
    aging = client.post(
        "/api/v1/analytics/settlement-aging",
        headers=admin_hdr,
        json={
            "currency": "USD",
            "as_of": "2026-12-22",
            "sla_cutoff_days": 3,
            "items": [
                {
                    "reference_id": "tx_1",
                    "merchant_id": "mrc_a",
                    "amount": "400.00",
                    "captured_date": "2026-12-21",
                },
                {
                    "reference_id": "tx_2",
                    "merchant_id": "mrc_a",
                    "amount": "600.00",
                    "captured_date": "2026-11-10",
                    "is_disputed": True,
                },
            ],
        },
    )
    assert aging.status_code == 200
    ag_data = aging.json()["data"]
    assert Decimal(str(ag_data["total_open_exposure"])) == Decimal("1000.0000")
    assert Decimal(str(ag_data["overdue_exposure"])) == Decimal("600.0000")
    assert Decimal(str(ag_data["disputed_exposure"])) == Decimal("600.0000")

    # Chargeback monitoring API
    cb = client.post(
        "/api/v1/fraud/chargeback-monitoring",
        headers=admin_hdr,
        json={
            "merchant_id": "mrc_a",
            "currency": "USD",
            "total_sales_count": 2000,
            "total_sales_volume": "100000.00",
            "disputes": [
                {"dispute_reference": f"d_{i}", "reason_code": "10.4", "amount": "50.00"}
                for i in range(30)
            ],
        },
    )
    assert cb.status_code == 200
    cb_data = cb.json()["data"]
    assert cb_data["monitoring_tier"] == "standard_program"
    assert Decimal(str(cb_data["dispute_count_bps"])) == Decimal("150.00")

    # Merchant underwriting API
    uw = client.post(
        "/api/v1/merchants/underwriting-score",
        headers=admin_hdr,
        json={
            "merchant_id": "mrc_a",
            "mcc_code": "5734",
            "country_code": "US",
            "months_in_operation": 40,
            "projected_monthly_volume": "120000.00",
            "average_ticket_amount": "150.00",
        },
    )
    assert uw.status_code == 200
    assert uw.json()["data"]["decision"] == "auto_approved"


def test_wallet_cross_currency_fx_quote_and_execute_api(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Verify customer multi-currency USD -> EUR wallet quote lock & execution HTTP API."""
    reset_risk_analytics_state()
    cust_id, cust_hdr = _user_headers(
        db_session, test_settings, username="fx_api_cust", role=UserRole.CUSTOMER
    )
    wsvc = WalletService(db_session)
    roles = frozenset({UserRole.CUSTOMER.value})
    usd_w = wsvc.create_wallet(
        owner_user_id=cust_id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.USD, wallet_type="customer"),
    )
    eur_w = wsvc.create_wallet(
        owner_user_id=cust_id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.EUR, wallet_type="customer"),
    )
    wsvc.credit_wallet(
        usd_w.id,
        WalletOperationRequest(amount=Decimal("250.00"), description="Seed USD balance"),
        actor_id=cust_id,
        actor_roles=roles,
    )

    locked = client.post(
        "/api/v1/wallets/fx-quote-lock",
        headers=cust_hdr,
        json={
            "source_wallet_id": usd_w.id,
            "target_wallet_id": eur_w.id,
            "source_amount": "100.00",
            "spread_bps": 40,
        },
    )
    assert locked.status_code == 201
    l_data = locked.json()["data"]
    qref = l_data["quote_reference"]
    assert l_data["source_currency"] == "USD"
    assert l_data["target_currency"] == "EUR"

    executed = client.post(
        "/api/v1/wallets/fx-quote-execute",
        headers=cust_hdr,
        json={"quote_reference": qref},
    )
    assert executed.status_code == 200
    e_data = executed.json()["data"]
    assert Decimal(str(e_data["debited_source_amount"])) == Decimal("100.0000")
    assert Decimal(str(e_data["credited_target_amount"])) > Decimal("80.0000")

    # Duplicate execute rejected as 409 Conflict
    dup = client.post(
        "/api/v1/wallets/fx-quote-execute",
        headers=cust_hdr,
        json={"quote_reference": qref},
    )
    assert dup.status_code == 409
