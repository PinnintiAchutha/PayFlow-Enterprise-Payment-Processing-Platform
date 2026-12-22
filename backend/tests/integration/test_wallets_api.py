"""Integration tests for Wallet REST endpoints, transfers, limits, and statements."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_wallet_api_full_workflow(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Create wallets, credit, debit, transfer, inspect statement, and admin freeze."""
    auth = AuthService(db_session, settings=test_settings)
    _, c1_tokens = auth.register_user(
        RegisterRequest(
            email="wal1@example.com",
            username="wal1",
            password="ValidPass!2026",
            full_name="Wallet User 1",
        )
    )
    _, c2_tokens = auth.register_user(
        RegisterRequest(
            email="wal2@example.com",
            username="wal2",
            password="ValidPass!2026",
            full_name="Wallet User 2",
        )
    )
    adm_u, adm_tokens = auth.register_user(
        RegisterRequest(
            email="wal_adm@example.com",
            username="wal_adm",
            password="ValidPass!2026",
            full_name="Wallet Admin",
        )
    )
    auth.assign_role(target_user_id=adm_u.id, role_name=UserRole.ADMIN, actor_id=adm_u.id)

    h1 = {"Authorization": f"Bearer {c1_tokens.access_token}"}
    h2 = {"Authorization": f"Bearer {c2_tokens.access_token}"}
    ha = {"Authorization": f"Bearer {adm_tokens.access_token}"}

    w1 = client.post(
        "/api/v1/wallets",
        json={"currency": "USD", "daily_limit": "500.00", "monthly_limit": "2000.00"},
        headers=h1,
    )
    assert w1.status_code == 201
    w1_id = w1.json()["data"]["id"]

    w2 = client.post("/api/v1/wallets", json={"currency": "USD"}, headers=h2)
    assert w2.status_code == 201
    w2_id = w2.json()["data"]["id"]

    # Credit w1 $400
    cred = client.post(
        f"/api/v1/wallets/{w1_id}/credit",
        json={"amount": "400.00", "description": "Initial funding"},
        headers=h1,
    )
    assert cred.status_code == 200
    assert cred.json()["data"]["balance_after"] == "400.0000"

    # Overdraft debit $450 rejected
    over = client.post(
        f"/api/v1/wallets/{w1_id}/debit",
        json={"amount": "450.00", "description": "Too large"},
        headers=h1,
    )
    assert over.status_code == 400
    assert over.json()["error"]["error_code"] == "INSUFFICIENT_FUNDS"

    # Transfer $125 from w1 to w2
    xfer = client.post(
        "/api/v1/wallets/transfer",
        json={
            "source_wallet_id": w1_id,
            "destination_wallet_id": w2_id,
            "amount": "125.00",
            "description": "Peer transfer",
        },
        headers=h1,
    )
    assert xfer.status_code == 200
    assert xfer.json()["data"]["debit"]["balance_after"] == "275.0000"
    assert xfer.json()["data"]["credit"]["balance_after"] == "125.0000"

    # Statement check
    stmt = client.get(f"/api/v1/wallets/{w1_id}/statement", headers=h1)
    assert stmt.status_code == 200
    assert stmt.json()["data"]["closing_balance"] == "275.0000"
    assert stmt.json()["data"]["total_credits"] == "400.0000"
    assert stmt.json()["data"]["total_debits"] == "125.0000"

    # Customer cannot freeze wallet; admin can
    assert (
        client.patch(
            f"/api/v1/wallets/{w1_id}/status",
            json={"status": "frozen"},
            headers=h1,
        ).status_code
        == 403
    )
    freeze = client.patch(
        f"/api/v1/wallets/{w1_id}/status",
        json={"status": "frozen"},
        headers=ha,
    )
    assert freeze.status_code == 200
    assert freeze.json()["data"]["status"] == "frozen"
