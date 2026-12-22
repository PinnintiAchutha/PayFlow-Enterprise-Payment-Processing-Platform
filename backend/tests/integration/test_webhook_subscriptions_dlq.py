"""Unit and integration tests for Webhook Subscriptions, Backoff Scheduling, and DLQ."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.v1.webhooks import reset_webhooks_for_tests
from app.core.config import Settings
from app.core.constants import UserRole
from app.core.exceptions import ConflictError, ValidationError
from app.core.seeder import EnterpriseSeeder
from app.notifications.dlq import DeliveryStatus, WebhookSubscriptionManager
from app.notifications.webhook_dispatcher import WebhookPayloadSigner
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_webhook_unit_wildcard_backoff_dlq_and_signature_refresh() -> None:
    """Verify wildcard matching, exponential backoff timings, DLQ promotion, and replay."""
    mgr = WebhookSubscriptionManager(default_max_attempts=3)

    with pytest.raises(ValidationError, match="https://"):
        mgr.register_subscription(
            owner_user_id="usr_1",
            merchant_id="mrc_1",
            target_url="ftp://invalid.example.com/hook",
            event_types=["payment.*"],
        )

    sub = mgr.register_subscription(
        owner_user_id="usr_1",
        merchant_id="mrc_1",
        target_url="https://hooks.merchant.example.com/payflow",
        event_types=["payment.*", "settlement.settled"],
    )
    assert sub.matches_event("payment.captured") is True
    assert sub.matches_event("payment.failed") is True
    assert sub.matches_event("settlement.settled") is True
    assert sub.matches_event("refund.completed") is False

    t0 = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
    queued = mgr.enqueue_event(
        event_type="payment.captured",
        data={"payment_reference": "pay_101", "amount": "95.00"},
        merchant_id="mrc_1",
        now=t0,
    )
    assert len(queued) == 1
    d = queued[0]
    assert d.status == DeliveryStatus.PENDING

    assert WebhookPayloadSigner.verify_signature(
        secret=sub.signing_secret,
        payload_json=d.payload_json,
        signature_header=d.signature_header,
        now_ts=int(t0.timestamp()),
    )

    # Attempt 1 fails (502) -> RETRYING with +10s backoff
    d = mgr.record_attempt_outcome(d.delivery_reference, http_status=502, now=t0)
    assert d.status == DeliveryStatus.RETRYING
    assert d.next_attempt_at == t0 + timedelta(seconds=10)
    assert mgr.list_due_deliveries(as_of=t0 + timedelta(seconds=5)) == []
    assert len(mgr.list_due_deliveries(as_of=t0 + timedelta(seconds=11))) == 1

    # Attempt 2 fails (503) -> +60s backoff
    t1 = t0 + timedelta(seconds=11)
    d = mgr.record_attempt_outcome(d.delivery_reference, http_status=503, now=t1)
    assert d.status == DeliveryStatus.RETRYING
    assert d.next_attempt_at == t1 + timedelta(seconds=60)

    # Attempt 3 fails (500) -> DEAD_LETTER
    t2 = t1 + timedelta(seconds=61)
    d = mgr.record_attempt_outcome(d.delivery_reference, http_status=500, now=t2)
    assert d.status == DeliveryStatus.DEAD_LETTER
    assert len(mgr.list_dead_letters(merchant_id="mrc_1")) == 1

    with pytest.raises(ConflictError, match="replayed"):
        mgr.record_attempt_outcome(d.delivery_reference, http_status=200, now=t2)

    # Replay from DLQ -> PENDING -> 200 DELIVERED
    t3 = t2 + timedelta(minutes=5)
    replayed = mgr.replay_dead_letter(d.delivery_reference, now=t3)
    assert replayed.status == DeliveryStatus.PENDING
    assert replayed.attempt_count == 0
    assert mgr.list_dead_letters(merchant_id="mrc_1") == []

    delivered = mgr.record_attempt_outcome(replayed.delivery_reference, http_status=200, now=t3)
    assert delivered.status == DeliveryStatus.DELIVERED
    assert delivered.delivered_at == t3


def test_webhook_subscriptions_dlq_rest_api_workflow_and_isolation(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify webhook registration, secret omission, cross-user guard, dispatch & DLQ replay."""
    reset_webhooks_for_tests()
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="wh_admin@example.com",
            username="wh_admin",
            password="AdminPass!2026",
            full_name="WH Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    m1, m1_tok = auth.register_user(
        RegisterRequest(
            email="wh_m1@example.com",
            username="wh_m1",
            password="MerchPass!2026",
            full_name="WH Merchant 1",
        )
    )
    auth.assign_role(target_user_id=m1.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    m2, m2_tok = auth.register_user(
        RegisterRequest(
            email="wh_m2@example.com",
            username="wh_m2",
            password="MerchPass!2026",
            full_name="WH Merchant 2",
        )
    )
    auth.assign_role(target_user_id=m2.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    admin_hdr = {"Authorization": f"Bearer {admin_tok.access_token}"}
    m1_hdr = {"Authorization": f"Bearer {m1_tok.access_token}"}
    m2_hdr = {"Authorization": f"Bearer {m2_tok.access_token}"}

    # Register webhook subscription for m1 -> secret returned only once
    sub_res = client.post(
        "/api/v1/webhooks/subscriptions",
        headers=m1_hdr,
        json={
            "merchant_id": "mrc_wh_01",
            "target_url": "https://api.store01.example.com/webhooks/payflow",
            "event_types": ["payment.captured", "refund.completed"],
        },
    )
    assert sub_res.status_code == 201
    sub_data = sub_res.json()["data"]
    sub_ref = sub_data["subscription_reference"]
    assert sub_data["signing_secret"].startswith("whsec_sim_")

    # GET list omits signing_secret
    m1_list = client.get("/api/v1/webhooks/subscriptions", headers=m1_hdr).json()["data"]
    assert len(m1_list) == 1
    assert "signing_secret" not in m1_list[0]

    # Cross-tenant guard: m2 cannot rotate m1's signing secret
    assert (
        client.post(
            f"/api/v1/webhooks/subscriptions/{sub_ref}/rotate-secret",
            headers=m2_hdr,
        ).status_code
        == 403
    )

    rot = client.post(
        f"/api/v1/webhooks/subscriptions/{sub_ref}/rotate-secret",
        headers=m1_hdr,
    )
    assert rot.status_code == 200
    assert rot.json()["data"]["signing_secret"] != sub_data["signing_secret"]

    # Merchant cannot invoke admin dispatch/DLQ endpoints
    assert (
        client.post(
            "/api/v1/webhooks/events/dispatch",
            headers=m1_hdr,
            json={"event_type": "payment.captured", "data": {"id": "p1"}},
        ).status_code
        == 403
    )

    # Dispatch payment.captured (max_attempts=2) -> fail x2 -> lands in DLQ -> replay -> 200
    disp = client.post(
        "/api/v1/webhooks/events/dispatch",
        headers=admin_hdr,
        json={
            "event_type": "payment.captured",
            "merchant_id": "mrc_wh_01",
            "data": {"payment_reference": "pay_wh_99", "amount": "140.00"},
            "max_attempts": 2,
        },
    )
    assert disp.status_code == 202
    deliv_ref = disp.json()["data"][0]["delivery_reference"]

    a1 = client.post(
        f"/api/v1/webhooks/deliveries/{deliv_ref}/attempt",
        headers=admin_hdr,
        json={"http_status": 504, "error_message": "Upstream gateway timeout"},
    )
    assert a1.status_code == 200
    assert a1.json()["data"]["status"] == DeliveryStatus.RETRYING.value

    a2 = client.post(
        f"/api/v1/webhooks/deliveries/{deliv_ref}/attempt",
        headers=admin_hdr,
        json={"http_status": 500, "error_message": "Receiver crash"},
    )
    assert a2.status_code == 200
    assert a2.json()["data"]["status"] == DeliveryStatus.DEAD_LETTER.value

    dlq_items = client.get(
        "/api/v1/webhooks/dlq?merchant_id=mrc_wh_01",
        headers=admin_hdr,
    ).json()["data"]
    assert len(dlq_items) == 1
    assert dlq_items[0]["delivery_reference"] == deliv_ref

    rep = client.post(f"/api/v1/webhooks/dlq/{deliv_ref}/replay", headers=admin_hdr)
    assert rep.status_code == 200
    assert rep.json()["data"]["status"] == DeliveryStatus.PENDING.value

    ok = client.post(
        f"/api/v1/webhooks/deliveries/{deliv_ref}/attempt",
        headers=admin_hdr,
        json={"http_status": 200},
    )
    assert ok.status_code == 200
    assert ok.json()["data"]["status"] == DeliveryStatus.DELIVERED.value
