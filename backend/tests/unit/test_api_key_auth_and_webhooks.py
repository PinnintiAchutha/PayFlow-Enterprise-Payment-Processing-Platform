"""Unit tests for X-API-Key authentication and HMAC webhook signing/dispatch."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from app.core.exceptions import AuthenticationError
from app.core.identifiers import generate_api_key, generate_reference
from app.models.auth import User
from app.models.users_merchants import APIClient
from app.notifications.webhook_dispatcher import (
    SimulatedWebhookDispatcher,
    WebhookPayloadSigner,
)
from app.security.api_key_auth import authenticate_api_key
from app.security.passwords import hash_password


def test_authenticate_api_key_checks_hash_expiry_and_revocation(db_session: Session) -> None:
    suffix = generate_reference("ak")
    user = User(
        email=f"ak_{suffix}@example.com",
        username=f"ak_{suffix}",
        password_hash=hash_password("ApiKeyPass!2026"),
        full_name="API Owner",
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    db_session.flush()

    raw_key, prefix, key_hash = generate_api_key("pf_sim")
    client = APIClient(
        owner_user_id=user.id,
        client_name="Test CLI Client",
        key_prefix=prefix,
        key_hash=key_hash,
        scopes_json='["payments:read", "reports:read"]',
        is_active=True,
        expires_at=datetime.now(UTC) + timedelta(days=30),
    )
    db_session.add(client)
    db_session.flush()

    principal = authenticate_api_key(raw_key, db_session)
    assert principal.owner_user.id == user.id
    assert principal.has_scope("payments:read") is True
    assert principal.has_scope("ledger:adjust") is False
    assert principal.api_client.last_used_at is not None

    with pytest.raises(AuthenticationError):
        authenticate_api_key("pf_sim_wrong_secret_key", db_session)

    # Expired key rejected
    client.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.flush()
    with pytest.raises(AuthenticationError):
        authenticate_api_key(raw_key, db_session)

    # Revoked key rejected
    client.expires_at = None
    client.is_active = False
    db_session.flush()
    with pytest.raises(AuthenticationError):
        authenticate_api_key(raw_key, db_session)


def test_webhook_hmac_signing_replay_guard_and_simulated_retry(db_session: Session) -> None:
    secret = "whsec_simulated_secret_key_for_payflow"
    signed = WebhookPayloadSigner.sign_payload(
        secret=secret,
        payload={"payment_reference": "pay_101", "status": "captured"},
        timestamp=1_700_000_000,
    )

    assert (
        WebhookPayloadSigner.verify_signature(
            secret=secret,
            payload_json=signed.payload_json,
            signature_header=signed.signature_header,
            now_ts=1_700_000_050,
        )
        is True
    )
    # Replay outside tolerance fails
    assert (
        WebhookPayloadSigner.verify_signature(
            secret=secret,
            payload_json=signed.payload_json,
            signature_header=signed.signature_header,
            now_ts=1_700_001_000,
        )
        is False
    )
    # Tampered payload fails
    assert (
        WebhookPayloadSigner.verify_signature(
            secret=secret,
            payload_json='{"tampered":true}',
            signature_header=signed.signature_header,
            now_ts=1_700_000_050,
        )
        is False
    )

    suffix = generate_reference("wh")
    user = User(
        email=f"wh_{suffix}@example.com",
        username=f"wh_{suffix}",
        password_hash=hash_password("WebhookPass!2026"),
        full_name="Webhook Owner",
        is_active=True,
        is_verified=True,
    )
    db_session.add(user)
    db_session.flush()

    dispatcher = SimulatedWebhookDispatcher(db_session)
    failed = dispatcher.dispatch_event(
        user_id=user.id,
        merchant_id="mrc_test_1",
        target_url="https://fail.example.com/webhooks",
        event_type="payment.captured",
        payload={"payment_reference": "pay_101"},
        signing_secret=secret,
        attempt=1,
    )
    assert failed.delivered is False
    assert failed.http_status_simulated == 503
    assert failed.next_retry_at is not None
