"""Integration edge-case matrix for Payment Processing and Virtual Wallet APIs."""

from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus, UserRole, WalletStatus
from app.core.seeder import EnterpriseSeeder
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def _setup_edge_actors(
    db_session: Session, test_settings: Settings
) -> tuple[dict[str, str], dict[str, str], dict[str, str], str]:
    """Provision admin, alice, bob headers plus a verified merchant ID."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="pw_admin@example.com",
            username="pw_admin",
            password="AdminPass!2026",
            full_name="PW Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    _, alice_tok = auth.register_user(
        RegisterRequest(
            email="pw_alice@example.com",
            username="pw_alice",
            password="CustPass!2026",
            full_name="PW Alice",
        )
    )
    _, bob_tok = auth.register_user(
        RegisterRequest(
            email="pw_bob@example.com",
            username="pw_bob",
            password="CustPass!2026",
            full_name="PW Bob",
        )
    )
    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert merch is not None

    return (
        {"Authorization": f"Bearer {admin_tok.access_token}"},
        {"Authorization": f"Bearer {alice_tok.access_token}"},
        {"Authorization": f"Bearer {bob_tok.access_token}"},
        merch.id,
    )


def test_payment_lifecycle_idempotency_partial_capture_void_and_declines(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Exercise delayed auth, partial capture, double-capture block, cancel, and declines."""
    admin_hdr, alice_hdr, _, merch_id = _setup_edge_actors(db_session, test_settings)

    # 1. Float rejection by schema validator
    bad_float = client.post(
        "/api/v1/payments",
        headers=alice_hdr,
        json={"merchant_id": merch_id, "amount": 19.99, "currency": "USD"},
    )
    assert bad_float.status_code == 422

    # 2. Idempotency replay & payload mismatch conflict
    idem_key = "edge-idem-pay-001"
    pay_req = {
        "merchant_id": merch_id,
        "amount": "120.00",
        "currency": "USD",
        "auto_capture": False,
        "description": "Delayed auth hold",
    }
    first = client.post(
        "/api/v1/payments",
        headers={**alice_hdr, "Idempotency-Key": idem_key},
        json=pay_req,
    )
    assert first.status_code == 201
    assert first.headers.get("X-Idempotent-Replay") is None
    pay_id = first.json()["data"]["id"]
    assert first.json()["data"]["status"] == "authorized"

    replay = client.post(
        "/api/v1/payments",
        headers={**alice_hdr, "Idempotency-Key": idem_key},
        json=pay_req,
    )
    assert replay.status_code == 201
    assert replay.headers.get("X-Idempotent-Replay") == "true"
    assert replay.json()["data"]["id"] == pay_id

    mismatch = client.post(
        "/api/v1/payments",
        headers={**alice_hdr, "Idempotency-Key": idem_key},
        json={**pay_req, "amount": "125.00"},
    )
    assert mismatch.status_code == 409

    # 3. Over-capture rejected; partial capture succeeds; double-capture blocked
    over_cap = client.post(
        f"/api/v1/payments/{pay_id}/capture",
        headers=admin_hdr,
        json={"amount": "150.00"},
    )
    assert over_cap.status_code in (400, 409, 422)

    cap_res = client.post(
        f"/api/v1/payments/{pay_id}/capture",
        headers=admin_hdr,
        json={"amount": "90.00"},
    )
    assert cap_res.status_code == 200
    assert cap_res.json()["data"]["status"] == "captured"
    assert Decimal(cap_res.json()["data"]["captured_amount"]) == Decimal("90.00")

    double_cap = client.post(
        f"/api/v1/payments/{pay_id}/capture",
        headers=admin_hdr,
        json={"amount": "10.00"},
    )
    assert double_cap.status_code == 409

    void_after_cap = client.post(
        f"/api/v1/payments/{pay_id}/cancel",
        headers=admin_hdr,
        json={"reason": "Cannot void after capture"},
    )
    assert void_after_cap.status_code == 409

    # 4. Separate uncaptured auth can be voided cleanly, then capture is blocked
    auth_only = client.post(
        "/api/v1/payments",
        headers=alice_hdr,
        json={
            "merchant_id": merch_id,
            "amount": "60.00",
            "currency": "USD",
            "auto_capture": False,
        },
    )
    assert auth_only.status_code == 201
    void_id = auth_only.json()["data"]["id"]
    cancelled = client.post(
        f"/api/v1/payments/{void_id}/cancel",
        headers=admin_hdr,
        json={"reason": "Customer cancelled order"},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["data"]["status"] == "cancelled"

    cap_voided = client.post(
        f"/api/v1/payments/{void_id}/capture",
        headers=admin_hdr,
        json={"amount": "60.00"},
    )
    assert cap_voided.status_code == 409

    # 5. Simulated gateway decline outcome records failed status
    declined = client.post(
        "/api/v1/payments",
        headers=alice_hdr,
        json={
            "merchant_id": merch_id,
            "amount": "42.00",
            "currency": "USD",
            "simulate_outcome": "decline",
        },
    )
    assert declined.status_code in (200, 201, 400, 402)
    if declined.status_code in (200, 201):
        assert declined.json()["data"]["status"] == "failed"


def test_wallet_limits_freeze_transfers_isolation_and_ledger_parity(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify wallet debit limits, peer transfers, cross-tenant block, and freeze states."""
    admin_hdr, alice_hdr, bob_hdr, _ = _setup_edge_actors(db_session, test_settings)

    w_alice_usd = client.post(
        "/api/v1/wallets",
        headers=alice_hdr,
        json={
            "currency": Currency.USD.value,
            "wallet_type": "customer",
            "daily_limit": "200.00",
            "monthly_limit": "500.00",
        },
    )
    assert w_alice_usd.status_code == 201
    alice_wallet_id = w_alice_usd.json()["data"]["id"]

    w_bob_usd = client.post(
        "/api/v1/wallets",
        headers=bob_hdr,
        json={"currency": Currency.USD.value, "wallet_type": "customer"},
    )
    assert w_bob_usd.status_code == 201
    bob_wallet_id = w_bob_usd.json()["data"]["id"]

    w_bob_eur = client.post(
        "/api/v1/wallets",
        headers=bob_hdr,
        json={"currency": Currency.EUR.value, "wallet_type": "customer"},
    )
    assert w_bob_eur.status_code == 201
    bob_eur_id = w_bob_eur.json()["data"]["id"]

    # Credit Alice USD wallet
    cred = client.post(
        f"/api/v1/wallets/{alice_wallet_id}/credit",
        headers=alice_hdr,
        json={"amount": "350.00", "description": "Initial wallet top-up"},
    )
    assert cred.status_code == 200

    # Cross-tenant guard: Bob cannot read or debit Alice's wallet
    assert client.get(f"/api/v1/wallets/{alice_wallet_id}", headers=bob_hdr).status_code == 403
    assert (
        client.post(
            f"/api/v1/wallets/{alice_wallet_id}/debit",
            headers=bob_hdr,
            json={"amount": "10.00", "description": "Unauthorized pull"},
        ).status_code
        == 403
    )

    # Insufficient balance rejected & balance preserved
    overdraft = client.post(
        f"/api/v1/wallets/{alice_wallet_id}/debit",
        headers=alice_hdr,
        json={"amount": "999.00", "description": "Overdraft probe"},
    )
    assert overdraft.status_code in (400, 422)

    # Daily limit exhaustion (> 200.00) blocked until limit is raised
    over_daily = client.post(
        f"/api/v1/wallets/{alice_wallet_id}/debit",
        headers=alice_hdr,
        json={"amount": "250.00", "description": "Over daily limit"},
    )
    assert over_daily.status_code in (400, 422)

    raise_limits = client.patch(
        f"/api/v1/wallets/{alice_wallet_id}/limits",
        headers=alice_hdr,
        json={"daily_limit": "500.00", "monthly_limit": "1500.00"},
    )
    assert raise_limits.status_code == 200

    # Currency mismatch on peer transfer rejected cleanly without altering balances
    curr_mismatch = client.post(
        "/api/v1/wallets/transfer",
        headers=alice_hdr,
        json={
            "source_wallet_id": alice_wallet_id,
            "destination_wallet_id": bob_eur_id,
            "amount": "50.00",
            "description": "Cross currency fail",
        },
    )
    assert curr_mismatch.status_code in (400, 422)

    # Valid same-currency peer transfer succeeds cleanly
    xfer = client.post(
        "/api/v1/wallets/transfer",
        headers=alice_hdr,
        json={
            "source_wallet_id": alice_wallet_id,
            "destination_wallet_id": bob_wallet_id,
            "amount": "125.00",
            "description": "Peer settlement",
        },
    )
    assert xfer.status_code == 200

    alice_after = client.get(f"/api/v1/wallets/{alice_wallet_id}", headers=alice_hdr).json()["data"]
    bob_after = client.get(f"/api/v1/wallets/{bob_wallet_id}", headers=bob_hdr).json()["data"]
    assert Decimal(alice_after["available_balance"]) == Decimal("225.0000")
    assert Decimal(bob_after["available_balance"]) == Decimal("125.0000")

    # Freeze wallet (requires admin/manage); customer blocked from status mutation
    assert (
        client.patch(
            f"/api/v1/wallets/{alice_wallet_id}/status",
            headers=alice_hdr,
            json={"status": WalletStatus.FROZEN.value},
        ).status_code
        == 403
    )
    frozen = client.patch(
        f"/api/v1/wallets/{alice_wallet_id}/status",
        headers=admin_hdr,
        json={"status": WalletStatus.FROZEN.value},
    )
    assert frozen.status_code == 200

    # Frozen wallet blocks debit until reactivated
    assert (
        client.post(
            f"/api/v1/wallets/{alice_wallet_id}/debit",
            headers=alice_hdr,
            json={"amount": "10.00", "description": "While frozen"},
        ).status_code
        in (400, 409, 422)
    )

    unfrozen = client.patch(
        f"/api/v1/wallets/{alice_wallet_id}/status",
        headers=admin_hdr,
        json={"status": WalletStatus.ACTIVE.value},
    )
    assert unfrozen.status_code == 200

    stmt_res = client.get(f"/api/v1/wallets/{alice_wallet_id}/statement", headers=alice_hdr)
    assert stmt_res.status_code == 200
    assert Decimal(stmt_res.json()["data"]["closing_balance"]) == Decimal("225.0000")

    # Full accounting and wallet chain invariants still hold after all operations
    inv_res = client.get("/api/v1/ledger/statements/verify-invariants", headers=admin_hdr)
    assert inv_res.status_code == 200
    assert inv_res.json()["data"]["all_passed"] is True
    assert inv_res.json()["data"]["violations"] == []
