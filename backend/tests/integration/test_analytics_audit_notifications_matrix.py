"""Integration matrix for Reporting/PDF exports, Audit hash-chains, and Notifications."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Currency, MerchantStatus, NotificationStatus, UserRole
from app.core.seeder import EnterpriseSeeder
from app.merchants.service import MerchantService
from app.models.finance_compliance import AuditLog
from app.models.users_merchants import Merchant
from app.schemas.auth import LoginRequest, RegisterRequest
from app.schemas.users_merchants import (
    MerchantRegisterRequest,
    MerchantVerificationDecisionRequest,
    MerchantVerificationSubmitRequest,
)
from app.services.auth_service import AuthService


def _setup_aan_actors(
    db_session: Session, test_settings: Settings
) -> dict[str, object]:
    """Provision admin, auditor, merchant1, merchant2, cust1, cust2 and verified merchants."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="aan_admin@example.com",
            username="aan_admin",
            password="AdminPass!2026",
            full_name="AAN Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    auditor, auditor_tok = auth.register_user(
        RegisterRequest(
            email="aan_auditor@example.com",
            username="aan_auditor",
            password="AuditPass!2026",
            full_name="AAN Auditor",
        )
    )
    auth.assign_role(target_user_id=auditor.id, role_name=UserRole.AUDITOR, actor_id=admin.id)

    m1_u, m1_tok = auth.register_user(
        RegisterRequest(
            email="aan_m1@example.com",
            username="aan_m1",
            password="MerchPass!2026",
            full_name="Merchant One",
        )
    )
    auth.assign_role(target_user_id=m1_u.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    m2_u, m2_tok = auth.register_user(
        RegisterRequest(
            email="aan_m2@example.com",
            username="aan_m2",
            password="MerchPass!2026",
            full_name="Merchant Two",
        )
    )
    auth.assign_role(target_user_id=m2_u.id, role_name=UserRole.MERCHANT, actor_id=admin.id)

    c1, c1_tok = auth.register_user(
        RegisterRequest(
            email="aan_c1@example.com",
            username="aan_c1",
            password="CustPass!2026",
            full_name="Buyer One",
        )
    )
    auth.login(LoginRequest(email_or_username="aan_c1@example.com", password="CustPass!2026"))

    c2, c2_tok = auth.register_user(
        RegisterRequest(
            email="aan_c2@example.com",
            username="aan_c2",
            password="CustPass!2026",
            full_name="Buyer Two",
        )
    )

    m_svc = MerchantService(db_session)
    merch1 = m_svc.register_merchant(
        m1_u.id,
        MerchantRegisterRequest(
            business_name="AAN Store Alpha",
            legal_name="AAN Alpha LLC",
            registration_number="REG-AAN-101",
            business_category="retail",
            support_email="alpha@aan.example.com",
            country_code="US",
            settlement_currency=Currency.USD,
        ),
    )
    m_svc.submit_for_verification(
        merch1.id,
        MerchantVerificationSubmitRequest(notes="Verify Alpha"),
        actor_id=m1_u.id,
        actor_roles=frozenset({UserRole.MERCHANT.value}),
    )
    m_svc.review_verification(
        merch1.id,
        MerchantVerificationDecisionRequest(decision="approve", notes="OK"),
        reviewer_id=admin.id,
    )

    merch2 = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value,
        Merchant.id != merch1.id,
    ).first()
    assert merch2 is not None

    return {
        "admin_hdr": {"Authorization": f"Bearer {admin_tok.access_token}"},
        "auditor_hdr": {"Authorization": f"Bearer {auditor_tok.access_token}"},
        "m1_hdr": {"Authorization": f"Bearer {m1_tok.access_token}"},
        "m2_hdr": {"Authorization": f"Bearer {m2_tok.access_token}"},
        "c1_hdr": {"Authorization": f"Bearer {c1_tok.access_token}"},
        "c2_hdr": {"Authorization": f"Bearer {c2_tok.access_token}"},
        "c1_id": c1.id,
        "c2_id": c2.id,
        "merch1_id": merch1.id,
        "merch2_id": merch2.id,
    }


def test_analytics_reports_pdf_csv_exports_and_merchant_isolation(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify daily/monthly/success/refund analytics, >366d validation, PDFs, & isolation."""
    ctx = _setup_aan_actors(db_session, test_settings)
    admin_hdr = ctx["admin_hdr"]  # type: ignore[assignment]
    m1_hdr = ctx["m1_hdr"]  # type: ignore[assignment]
    c1_hdr = ctx["c1_hdr"]  # type: ignore[assignment]
    merch1_id = ctx["merch1_id"]  # type: ignore[assignment]
    merch2_id = ctx["merch2_id"]  # type: ignore[assignment]

    # Empty historical range exports clean zero PDF/CSV without errors
    empty_pdf = client.get(
        "/api/v1/reports/summary/export?format=pdf&date_from=2020-01-01&date_to=2020-01-05",
        headers=admin_hdr,
    )
    assert empty_pdf.status_code == 200
    assert empty_pdf.content.startswith(b"%PDF-1.")

    # Range > 366 days cleanly rejected
    too_long = client.get(
        "/api/v1/reports/daily?date_from=2020-01-01&date_to=2023-01-01",
        headers=admin_hdr,
    )
    assert too_long.status_code in (400, 422)

    # Create real payments + partial refund on merch1
    p1 = client.post(
        "/api/v1/payments",
        headers=c1_hdr,
        json={"merchant_id": merch1_id, "amount": "180.00", "currency": "USD"},
    ).json()["data"]
    client.post(
        "/api/v1/payments",
        headers=c1_hdr,
        json={
            "merchant_id": merch1_id,
            "amount": "20.00",
            "currency": "USD",
            "simulate_outcome": "decline",
        },
    )
    client.post(
        "/api/v1/refunds",
        headers=m1_hdr,
        json={"payment_id": p1["id"], "amount": "30.00", "reason": "Analytics adjustment"},
    )

    # Merchant isolation on reports
    assert (
        client.get(
            f"/api/v1/reports/merchants?merchant_id={merch2_id}",
            headers=m1_hdr,
        ).status_code
        == 403
    )

    daily = client.get("/api/v1/reports/daily", headers=m1_hdr).json()["data"]
    assert Decimal(daily["total_gross_volume"]) == Decimal("180.00")

    sr = client.get(
        f"/api/v1/reports/success-rate?merchant_id={merch1_id}",
        headers=m1_hdr,
    ).json()["data"]
    assert sr["overall_attempts"] == 2
    assert sr["overall_successful"] == 1
    assert Decimal(sr["overall_success_rate_percent"]) == Decimal("50.00")

    # Summary & merchant exports work for both PDF and CSV
    for path in (
        "/api/v1/reports/summary/export?format=pdf",
        "/api/v1/reports/summary/export?format=csv",
        "/api/v1/reports/merchants/export?format=pdf",
        "/api/v1/reports/merchants/export?format=csv",
    ):
        resp = client.get(path, headers=admin_hdr)
        assert resp.status_code == 200
        if "format=pdf" in path:
            assert resp.content.startswith(b"%PDF-1.")
        else:
            assert "," in resp.text


def test_audit_hash_chain_tamper_detection_telemetry_and_retention_purge(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify hash-chain validity, DB tampering detection, telemetry, and retention purge."""
    ctx = _setup_aan_actors(db_session, test_settings)
    admin_hdr = ctx["admin_hdr"]  # type: ignore[assignment]
    auditor_hdr = ctx["auditor_hdr"]  # type: ignore[assignment]
    c1_hdr = ctx["c1_hdr"]  # type: ignore[assignment]
    c2_id = ctx["c2_id"]  # type: ignore[assignment]

    # Permission changes & login history endpoints reflect recorded events
    perm_res = client.get("/api/v1/audit/permission-changes", headers=auditor_hdr)
    assert perm_res.status_code == 200
    assert len(perm_res.json()["items"]) >= 3

    # Regular customer attempting to inspect another user's login history stays scoped to self
    c1_hist = client.get(
        f"/api/v1/audit/login-history?user_id={c2_id}",
        headers=c1_hdr,
    )
    assert c1_hist.status_code == 200
    assert all(row["actor_user_id"] != c2_id for row in c1_hist.json()["items"])

    # Telemetry API usage middleware recorded requests cleanly
    usage_sum = client.get("/api/v1/audit/api-usage/summary", headers=auditor_hdr)
    assert usage_sum.status_code == 200
    assert usage_sum.json()["data"]["total_requests"] >= 2

    # Hash chain starts completely valid
    clean_chain = client.get("/api/v1/audit/verify-chain", headers=auditor_hdr).json()["data"]
    assert clean_chain["is_valid"] is True
    assert clean_chain["total_entries"] >= 4

    # Simulate direct database tampering on an audit row -> chain detector catches it
    target_log = db_session.query(AuditLog).order_by(AuditLog.created_at.asc()).first()
    assert target_log is not None
    target_log.action = "tampered.rogue.action"
    db_session.commit()

    broken_chain = client.get("/api/v1/audit/verify-chain", headers=auditor_hdr).json()["data"]
    assert broken_chain["is_valid"] is False
    assert broken_chain["broken_at_reference"] == target_log.event_reference

    # Future as_of retention purge cleans expired records while current preserves recent rows
    preserve = client.post("/api/v1/audit/retention/purge", headers=admin_hdr).json()["data"]
    assert preserve["purged_entries"] == 0

    future_cutoff = (
        datetime.now(UTC) + timedelta(days=test_settings.audit_retention_days + 30)
    ).isoformat()
    purged = client.post(
        "/api/v1/audit/retention/purge",
        params={"as_of": future_cutoff},
        headers=admin_hdr,
    ).json()["data"]
    assert purged["purged_entries"] >= 1


def test_notification_dispatch_cross_tenant_isolation_and_badge_counts(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Verify notification dispatch, cross-user 403/404 isolation, read/archive & badges."""
    ctx = _setup_aan_actors(db_session, test_settings)
    admin_hdr = ctx["admin_hdr"]  # type: ignore[assignment]
    c1_hdr = ctx["c1_hdr"]  # type: ignore[assignment]
    c2_hdr = ctx["c2_hdr"]  # type: ignore[assignment]
    c1_id = ctx["c1_id"]  # type: ignore[assignment]

    # Non-admin blocked from custom notification send
    assert (
        client.post(
            "/api/v1/notifications/send",
            headers=c1_hdr,
            json={
                "user_id": c1_id,
                "category": "system_notice",
                "title": "Blocked",
                "message": "Customer cannot dispatch notifications.",
            },
        ).status_code
        == 403
    )

    # Admin sends two custom notifications to c1
    for idx in (1, 2):
        sent = client.post(
            "/api/v1/notifications/send",
            headers=admin_hdr,
            json={
                "user_id": c1_id,
                "category": "compliance_notice",
                "title": f"Notice {idx}",
                "message": f"Compliance reminder #{idx}",
            },
        )
        assert sent.status_code == 201

    badge_before = client.get("/api/v1/notifications/unread-count", headers=c1_hdr).json()["data"]
    assert badge_before["unread_count"] == 2

    items = client.get("/api/v1/notifications", headers=c1_hdr).json()["items"]
    n1_id = items[0]["id"]

    # Cross-tenant guard: c2 cannot mark read or archive c1's notification
    assert (
        client.post(f"/api/v1/notifications/{n1_id}/read", headers=c2_hdr).status_code
        in (403, 404)
    )
    assert (
        client.post(f"/api/v1/notifications/{n1_id}/archive", headers=c2_hdr).status_code
        in (403, 404)
    )

    # c1 marks one read -> unread count drops to 1, archives it -> status archived
    r_one = client.post(f"/api/v1/notifications/{n1_id}/read", headers=c1_hdr)
    assert r_one.status_code == 200
    assert r_one.json()["data"]["status"] == NotificationStatus.READ.value
    assert (
        client.get("/api/v1/notifications/unread-count", headers=c1_hdr).json()["data"][
            "unread_count"
        ]
        == 1
    )

    arch = client.post(f"/api/v1/notifications/{n1_id}/archive", headers=c1_hdr)
    assert arch.status_code == 200
    assert arch.json()["data"]["status"] == NotificationStatus.ARCHIVED.value

    # Mark all remaining read -> badge reaches 0
    read_all = client.post("/api/v1/notifications/read-all", headers=c1_hdr)
    assert read_all.status_code == 200
    assert read_all.json()["data"]["updated_count"] == 1
    assert (
        client.get("/api/v1/notifications/unread-count", headers=c1_hdr).json()["data"][
            "unread_count"
        ]
        == 0
    )
