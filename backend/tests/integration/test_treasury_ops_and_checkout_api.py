"""Integration tests for period close, treasury sweeps, statement parsing & 3DS2 checkout."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.treasury_ops import reset_treasury_ops_state
from app.core.config import Settings
from app.core.constants import UserRole
from app.core.seeder import EnterpriseSeeder
from app.ledger.period_close import AccountingPeriodCloseEngine
from app.schemas.auth import LoginRequest, RegisterRequest
from app.services.auth_service import AuthService


def _super_admin_headers(db_session: Session, test_settings: Settings) -> dict[str, str]:
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)
    sa, _ = auth.register_user(
        RegisterRequest(
            email="treasury_ops_sa@example.com",
            username="treasury_ops_sa",
            password="SuperPass!2026",
            full_name="Treasury Ops Admin",
        )
    )
    auth.assign_role(target_user_id=sa.id, role_name=UserRole.SUPER_ADMIN, actor_id=sa.id)
    _, fresh_tok = auth.login(
        LoginRequest(email_or_username="treasury_ops_sa", password="SuperPass!2026")
    )
    return {"Authorization": f"Bearer {fresh_tok.access_token}"}


def test_accounting_period_close_and_treasury_sweep_endpoints(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Exercise fiscal period checklist -> soft close -> hard lock and hub-spoke sweep API."""
    reset_treasury_ops_state()
    hdr = _super_admin_headers(db_session, test_settings)

    opened = client.post(
        "/api/v1/ledger/periods",
        headers=hdr,
        json={
            "period_code": "2026-12",
            "start_date": "2026-12-01",
            "end_date": "2026-12-31",
        },
    )
    assert opened.status_code == 201
    assert opened.json()["data"]["status"] == "open"

    # Premature close before tasks complete -> 409 conflict
    premature = client.post(
        "/api/v1/ledger/periods/2026-12/transition",
        headers=hdr,
        json={"target_status": "soft_closed"},
    )
    assert premature.status_code == 409

    for task_name in AccountingPeriodCloseEngine.REQUIRED_CLOSE_TASKS:
        t_res = client.post(f"/api/v1/ledger/periods/2026-12/tasks/{task_name}", headers=hdr)
        assert t_res.status_code == 200
        assert t_res.json()["data"]["checklist_completed"][task_name] is True

    soft = client.post(
        "/api/v1/ledger/periods/2026-12/transition",
        headers=hdr,
        json={"target_status": "soft_closed", "trial_balance_digest": "sha256_tb_dec"},
    )
    assert soft.status_code == 200 and soft.json()["data"]["status"] == "soft_closed"

    hard = client.post(
        "/api/v1/ledger/periods/2026-12/transition",
        headers=hdr,
        json={"target_status": "hard_locked", "trial_balance_digest": "sha256_tb_dec"},
    )
    assert hard.status_code == 200
    assert hard.json()["data"]["status"] == "hard_locked"
    assert hard.json()["data"]["certification_hash"] is not None

    fetched = client.get("/api/v1/ledger/periods/2026-12", headers=hdr)
    assert fetched.status_code == 200 and fetched.json()["data"]["status"] == "hard_locked"

    # Zero-balance treasury sweep rebalance
    sweep = client.post(
        "/api/v1/settlements/treasury-sweep",
        headers=hdr,
        json={
            "currency": "USD",
            "pools": [
                {
                    "account_code": "HUB-USD",
                    "current_balance": "50000.00",
                    "target_minimum_balance": "10000.00",
                    "target_maximum_balance": "200000.00",
                    "is_hub": True,
                },
                {
                    "account_code": "SPOKE-SURPLUS",
                    "current_balance": "35000.00",
                    "target_minimum_balance": "5000.00",
                    "target_maximum_balance": "20000.00",
                    "is_hub": False,
                },
                {
                    "account_code": "SPOKE-DEFICIT",
                    "current_balance": "1000.00",
                    "target_minimum_balance": "8000.00",
                    "target_maximum_balance": "25000.00",
                    "is_hub": False,
                },
            ],
        },
    )
    assert sweep.status_code == 200
    s_data = sweep.json()["data"]
    assert s_data["transfers_count"] == 2
    assert Decimal(str(s_data["total_volume_moved"])) == Decimal("22000.0000")


def test_statement_parser_and_checkout_3ds2_api_lifecycle(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Exercise BAI2/MT940 statement parsing endpoint and hosted checkout 3DS2 flow."""
    reset_treasury_ops_state()
    hdr = _super_admin_headers(db_session, test_settings)

    bai2_payload = (
        "01,PAYFLOW01,BANKUS33,261222,0800,1/\n"
        "03,CLR-01,USD,010,50000,,,015,75000/\n"
        "16,175,25000,,BREF1,CREF1,Settlement deposit/\n"
        "49,75000,1/\n"
    )
    parsed_res = client.post(
        "/api/v1/reconciliation/statements/parse",
        headers=hdr,
        json={"statement_format": "bai2", "raw_content": bai2_payload},
    )
    assert parsed_res.status_code == 200
    p_data = parsed_res.json()["data"]
    assert p_data["format_name"] == "BAI2"
    assert p_data["balance_checksum_valid"] is True
    assert Decimal(str(p_data["closing_balance"])) == Decimal("750.0000")

    # Checkout session -> 3DS start -> wrong OTP (400) -> valid OTP -> complete
    chk = client.post(
        "/api/v1/payments/checkout-sessions",
        headers=hdr,
        json={
            "merchant_id": "mrc_demo_01",
            "currency": "USD",
            "line_items": [
                {
                    "sku": "ENT-LIC",
                    "description": "Enterprise Gateway License",
                    "quantity": 1,
                    "unit_price": "400.00",
                }
            ],
            "tax_amount": "40.00",
            "shipping_amount": "0.00",
            "three_ds_threshold": "250.00",
        },
    )
    assert chk.status_code == 201
    c_data = chk.json()["data"]
    ref = c_data["session_reference"]
    assert c_data["require_3ds"] is True
    assert Decimal(str(c_data["total_amount"])) == Decimal("440.0000")

    started = client.post(
        f"/api/v1/payments/checkout-sessions/{ref}/3ds/start",
        headers=hdr,
        json={"simulated_otp": "246810"},
    )
    assert started.status_code == 200
    assert started.json()["data"]["status"] == "awaiting_3ds"

    bad_otp = client.post(
        f"/api/v1/payments/checkout-sessions/{ref}/3ds/verify",
        headers=hdr,
        json={"submitted_otp": "999999"},
    )
    assert bad_otp.status_code == 422

    good_otp = client.post(
        f"/api/v1/payments/checkout-sessions/{ref}/3ds/verify",
        headers=hdr,
        json={"submitted_otp": "246810"},
    )
    assert good_otp.status_code == 200
    assert good_otp.json()["data"]["status"] == "authorized"

    completed = client.post(
        f"/api/v1/payments/checkout-sessions/{ref}/complete",
        headers=hdr,
        json={"payment_reference": "pay_sim_440_ok"},
    )
    assert completed.status_code == 200
    assert completed.json()["data"]["status"] == "completed"
