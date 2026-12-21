"""Integration tests for API client creation, rotation, verification, and revocation."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError
from app.services.api_client_service import APIClientService


def test_api_client_lifecycle(client: TestClient, db_session: Session) -> None:
    """Merchants can issue, list, rotate, authenticate with, and revoke API keys."""
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "devmerchant@example.com",
            "username": "devmerchant",
            "password": "ValidPass!2026",
            "full_name": "Dev Merchant",
            "account_type": "merchant",
        },
    )
    headers = {"Authorization": f"Bearer {reg.json()['data']['access_token']}"}

    m_res = client.post(
        "/api/v1/merchants",
        json={
            "business_name": "DevPay Co",
            "legal_name": "DevPay Co Inc",
            "registration_number": "EIN-445566",
            "business_category": "api_services",
            "support_email": "devpay@example.com",
        },
        headers=headers,
    )
    merchant_id = m_res.json()["data"]["id"]

    create_res = client.post(
        "/api/v1/api-clients",
        json={
            "client_name": "Production Webhook Client",
            "merchant_id": merchant_id,
            "scopes": ["payments:initiate", "payments:read"],
            "rate_limit_per_minute": 300,
        },
        headers=headers,
    )
    assert create_res.status_code == 201
    created = create_res.json()["data"]
    client_id = created["id"]
    first_raw_key = created["raw_api_key"]
    assert first_raw_key.startswith("pf_sim_")

    # Verify raw key authenticates cleanly via service
    svc = APIClientService(db_session)
    authed = svc.authenticate_raw_key(first_raw_key)
    assert authed.id == client_id
    assert authed.last_used_at is not None

    # List clients omits raw_api_key
    list_res = client.get("/api/v1/api-clients", headers=headers)
    assert list_res.status_code == 200
    assert len(list_res.json()["data"]) == 1
    assert "raw_api_key" not in list_res.json()["data"][0]

    # Rotate key invalidates previous key
    rot_res = client.post(f"/api/v1/api-clients/{client_id}/rotate", headers=headers)
    assert rot_res.status_code == 200
    second_raw_key = rot_res.json()["data"]["raw_api_key"]
    assert second_raw_key != first_raw_key

    with pytest.raises(AuthenticationError):
        svc.authenticate_raw_key(first_raw_key)
    assert svc.authenticate_raw_key(second_raw_key).id == client_id

    # Revoke client invalidates rotated key
    del_res = client.delete(f"/api/v1/api-clients/{client_id}", headers=headers)
    assert del_res.status_code == 200
    assert del_res.json()["data"]["is_active"] is False

    with pytest.raises(AuthenticationError):
        svc.authenticate_raw_key(second_raw_key)
