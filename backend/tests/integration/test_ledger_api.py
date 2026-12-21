"""Integration tests for Ledger accounts, journal posting, and trial balance endpoints."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import UserRole
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_ledger_api_accounts_journals_and_trial_balance(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Super admin can post balanced journals; unbalanced rejected; trial balance verifies."""
    auth = AuthService(db_session, settings=test_settings)
    sa_user, sa_tokens = auth.register_user(
        RegisterRequest(
            email="ledger_sa@example.com",
            username="ledger_sa",
            password="ValidPass!2026",
            full_name="Super Admin",
        )
    )
    auth.assign_role(target_user_id=sa_user.id, role_name=UserRole.SUPER_ADMIN, actor_id=sa_user.id)

    _, cust_tokens = auth.register_user(
        RegisterRequest(
            email="ledger_c@example.com",
            username="ledger_c",
            password="ValidPass!2026",
            full_name="Customer",
        )
    )

    sa_headers = {"Authorization": f"Bearer {sa_tokens.access_token}"}
    cust_headers = {"Authorization": f"Bearer {cust_tokens.access_token}"}

    # Customer blocked from ledger
    assert client.get("/api/v1/ledger/accounts", headers=cust_headers).status_code == 403

    accts = client.get("/api/v1/ledger/accounts?currency=USD", headers=sa_headers)
    assert accts.status_code == 200
    assert len(accts.json()["data"]) >= 6

    # Unbalanced journal fails 422
    bad_jnl = client.post(
        "/api/v1/ledger/journals",
        json={
            "currency": "USD",
            "reference_type": "adjustment",
            "reference_id": "adj_bad",
            "lines": [
                {
                    "account_code": "ASSET_PLATFORM_CLEARING_USD",
                    "direction": "debit",
                    "amount": "100.00",
                },
                {
                    "account_code": "REV_PLATFORM_FEES_USD",
                    "direction": "credit",
                    "amount": "50.00",
                },
            ],
        },
        headers=sa_headers,
    )
    assert bad_jnl.status_code == 422

    # Balanced journal succeeds
    ok_jnl = client.post(
        "/api/v1/ledger/journals",
        json={
            "currency": "USD",
            "reference_type": "adjustment",
            "reference_id": "adj_ok",
            "lines": [
                {
                    "account_code": "ASSET_PLATFORM_CLEARING_USD",
                    "direction": "debit",
                    "amount": "75.00",
                },
                {
                    "account_code": "REV_PLATFORM_FEES_USD",
                    "direction": "credit",
                    "amount": "75.00",
                },
            ],
        },
        headers=sa_headers,
    )
    assert ok_jnl.status_code == 201
    assert len(ok_jnl.json()["data"]) == 2

    tb = client.get("/api/v1/ledger/trial-balance?currency=USD", headers=sa_headers)
    assert tb.status_code == 200
    assert tb.json()["data"]["is_balanced"] is True
    assert tb.json()["data"]["total_debits"] == "75.0000"
