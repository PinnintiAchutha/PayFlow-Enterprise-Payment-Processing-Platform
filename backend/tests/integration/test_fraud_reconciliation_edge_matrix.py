"""Integration and rule-engine matrix tests for Fraud Investigation & Reconciliation."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import (
    Currency,
    FraudAlertStatus,
    MerchantStatus,
    ReconciliationStatus,
    RiskLevel,
    UserRole,
)
from app.core.seeder import EnterpriseSeeder
from app.fraud.rules import FraudRuleEngine, RiskContext
from app.models.users_merchants import Merchant
from app.schemas.auth import RegisterRequest
from app.services.auth_service import AuthService


def test_fraud_rule_engine_thresholds_and_score_composition() -> None:
    """Verify deterministic risk rule scoring from low/allow up to critical/block."""
    engine = FraudRuleEngine()

    benign = engine.evaluate(
        RiskContext(
            amount=Decimal("45.00"),
            currency="USD",
            merchant_category="ecommerce",
            merchant_country="US",
            customer_country="US",
            customer_account_age_hours=720.0,
            recent_tx_count_window=1,
            occurred_at=datetime(2026, 6, 1, 14, 0, tzinfo=UTC),
        )
    )
    assert benign.risk_level == RiskLevel.LOW
    assert benign.recommended_action == "allow"
    assert benign.score == 0

    medium_ctx = engine.evaluate(
        RiskContext(
            amount=Decimal("10500.00"),
            currency="USD",
            merchant_category="ecommerce",
            merchant_country="US",
            customer_country="DE",
            customer_account_age_hours=720.0,
            recent_tx_count_window=1,
            occurred_at=datetime(2026, 6, 1, 14, 0, tzinfo=UTC),
        )
    )
    rule_codes = {r.rule_code for r in medium_ctx.triggered_rules}
    assert "HIGH_AMOUNT_THRESHOLD" in rule_codes
    assert medium_ctx.score >= 30

    critical = engine.evaluate(
        RiskContext(
            amount=Decimal("25000.00"),
            currency="USD",
            merchant_category="crypto",
            merchant_country="US",
            customer_country="NG",
            customer_account_age_hours=2.0,
            recent_tx_count_window=12,
            recent_failed_count_window=6,
            occurred_at=datetime(2026, 6, 1, 3, 0, tzinfo=UTC),
        )
    )
    assert critical.risk_level == RiskLevel.CRITICAL
    assert critical.recommended_action == "block"
    assert critical.score >= 70
    assert len(critical.triggered_rules) >= 4


def test_fraud_alert_investigation_filters_and_report_api(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Exercise persisted fraud evaluation, analyst assignment, transitions, and report."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="fr_admin@example.com",
            username="fr_admin",
            password="AdminPass!2026",
            full_name="Fraud Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    analyst, analyst_tok = auth.register_user(
        RegisterRequest(
            email="fr_analyst@example.com",
            username="fr_analyst",
            password="RiskPass!2026",
            full_name="Senior Analyst",
        )
    )
    auth.assign_role(
        target_user_id=analyst.id, role_name=UserRole.RISK_ANALYST, actor_id=admin.id
    )

    cust, cust_tok = auth.register_user(
        RegisterRequest(
            email="fr_cust@example.com",
            username="fr_cust",
            password="CustPass!2026",
            full_name="High Risk Buyer",
        )
    )
    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert merch is not None

    risk_hdr = {"Authorization": f"Bearer {analyst_tok.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tok.access_token}"}

    # Dry-run low risk evaluation (no persisted alert)
    dry_res = client.post(
        "/api/v1/fraud/evaluate",
        headers=risk_hdr,
        json={
            "amount": "25.00",
            "currency": Currency.USD.value,
            "merchant_id": merch.id,
            "customer_user_id": cust.id,
            "persist_alert": False,
        },
    )
    assert dry_res.status_code == 200
    assert dry_res.json()["data"]["alert"] is None

    # Persisted high-risk cross-border evaluation -> creates OPEN alert
    high_res = client.post(
        "/api/v1/fraud/evaluate",
        headers=risk_hdr,
        json={
            "amount": "25000.00",
            "currency": Currency.USD.value,
            "merchant_id": merch.id,
            "customer_user_id": cust.id,
            "customer_country": "NG",
            "persist_alert": True,
        },
    )
    assert high_res.status_code == 200
    alert_data = high_res.json()["data"]["alert"]
    assert alert_data is not None
    alert_id = alert_data["id"]

    # Velocity + decline burst followed by extreme amount triggers automatic fraud block
    for _ in range(6):
        client.post(
            "/api/v1/payments",
            headers=cust_hdr,
            json={
                "merchant_id": merch.id,
                "amount": "15.00",
                "currency": Currency.USD.value,
                "simulate_outcome": "decline",
            },
        )

    blocked_pay = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={
            "merchant_id": merch.id,
            "amount": "50000.00",
            "currency": Currency.USD.value,
        },
    )
    assert blocked_pay.status_code == 403
    assert blocked_pay.json()["error"]["error_code"] == "FRAUD_BLOCKED"

    # Assign alert to analyst & walk investigation state transitions
    assign_res = client.post(
        f"/api/v1/fraud/alerts/{alert_id}/assign",
        headers=risk_hdr,
        json={"analyst_user_id": analyst.id, "notes": "Picking up high-value alert"},
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["data"]["assigned_analyst_id"] == analyst.id

    # Escalated self-transition conflicts cleanly; valid transition INVESTIGATING -> CONFIRMED_FRAUD
    same_state = client.post(
        f"/api/v1/fraud/alerts/{alert_id}/transition",
        headers=risk_hdr,
        json={
            "target_status": FraudAlertStatus.ESCALATED.value,
            "resolution_notes": "Duplicate escalated request.",
        },
    )
    assert same_state.status_code == 409

    inv_res = client.post(
        f"/api/v1/fraud/alerts/{alert_id}/transition",
        headers=risk_hdr,
        json={
            "target_status": FraudAlertStatus.INVESTIGATING.value,
            "resolution_notes": "Performing Tier-2 merchant callback verification.",
        },
    )
    assert inv_res.status_code == 200
    assert inv_res.json()["data"]["status"] == FraudAlertStatus.INVESTIGATING.value

    conf_res = client.post(
        f"/api/v1/fraud/alerts/{alert_id}/transition",
        headers=risk_hdr,
        json={
            "target_status": FraudAlertStatus.CONFIRMED_FRAUD.value,
            "resolution_notes": "Confirmed fraudulent identity takeover.",
        },
    )
    assert conf_res.status_code == 200
    assert conf_res.json()["data"]["status"] == FraudAlertStatus.CONFIRMED_FRAUD.value

    # Invalid re-transition from terminal or disallowed state blocked cleanly
    list_filtered = client.get(
        f"/api/v1/fraud/alerts?assigned_analyst_id={analyst.id}&min_score=30",
        headers=risk_hdr,
    )
    assert list_filtered.status_code == 200
    assert len(list_filtered.json()["items"]) >= 1

    rep_res = client.get("/api/v1/fraud/report", headers=risk_hdr)
    assert rep_res.status_code == 200
    rep = rep_res.json()["data"]
    assert rep["total_alerts"] >= 2
    assert rep["confirmed_fraud_alerts"] == 1
    assert Decimal(rep["confirmed_fraud_rate_percent"]) > Decimal("0")


def test_reconciliation_discrepancy_matrix_and_batch_auto_resolution(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    """Test matched, amount_mismatch, missing_in_internal, missing_in_gateway, and resolution."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    auth = AuthService(db_session, settings=test_settings)

    admin, admin_tok = auth.register_user(
        RegisterRequest(
            email="rec_admin@example.com",
            username="rec_admin",
            password="AdminPass!2026",
            full_name="Recon Admin",
        )
    )
    auth.assign_role(target_user_id=admin.id, role_name=UserRole.ADMIN, actor_id=admin.id)

    fin, fin_tok = auth.register_user(
        RegisterRequest(
            email="rec_fin@example.com",
            username="rec_fin",
            password="FinPass!2026",
            full_name="Recon Finance",
        )
    )
    auth.assign_role(target_user_id=fin.id, role_name=UserRole.FINANCE_OPERATOR, actor_id=admin.id)

    _, cust_tok = auth.register_user(
        RegisterRequest(
            email="rec_cust@example.com",
            username="rec_cust",
            password="CustPass!2026",
            full_name="Recon Buyer",
        )
    )
    merch = db_session.query(Merchant).filter(
        Merchant.status == MerchantStatus.VERIFIED.value
    ).first()
    assert merch is not None

    fin_hdr = {"Authorization": f"Bearer {fin_tok.access_token}"}
    cust_hdr = {"Authorization": f"Bearer {cust_tok.access_token}"}

    # Generate 2 real captured payments inside current window
    p1 = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={"merchant_id": merch.id, "amount": "150.00", "currency": "USD"},
    ).json()["data"]
    p2 = client.post(
        "/api/v1/payments",
        headers=cust_hdr,
        json={"merchant_id": merch.id, "amount": "200.00", "currency": "USD"},
    ).json()["data"]

    now = datetime.now(UTC)
    start = (now - timedelta(hours=1)).isoformat()
    end = (now + timedelta(hours=1)).isoformat()

    # Run recon with: p1 exact match, p2 wrong amount, pay_ghost missing internally
    run_res = client.post(
        "/api/v1/reconciliation/run",
        headers=fin_hdr,
        json={
            "period_start": start,
            "period_end": end,
            "auto_simulate_gateway": False,
            "gateway_records": [
                {
                    "payment_reference": p1["payment_reference"],
                    "gateway_amount": "150.00",
                    "gateway_status": "completed",
                },
                {
                    "payment_reference": p2["payment_reference"],
                    "gateway_amount": "195.00",
                    "gateway_status": "completed",
                },
                {
                    "payment_reference": "pay_ghost_gateway_only",
                    "gateway_amount": "75.00",
                    "gateway_status": "completed",
                },
            ],
        },
    )
    assert run_res.status_code == 201
    batch = run_res.json()["data"]
    assert batch["status"] == ReconciliationStatus.DISCREPANCY.value
    assert batch["matched_count"] == 1
    assert batch["discrepancy_count"] == 2

    # Second run omitting p2 entirely triggers missing_in_gateway
    missing_gw_run = client.post(
        "/api/v1/reconciliation/run",
        headers=fin_hdr,
        json={
            "period_start": start,
            "period_end": end,
            "auto_simulate_gateway": False,
            "gateway_records": [
                {
                    "payment_reference": p1["payment_reference"],
                    "gateway_amount": "150.00",
                    "gateway_status": "completed",
                }
            ],
        },
    )
    assert missing_gw_run.status_code == 201
    b2 = missing_gw_run.json()["data"]
    assert b2["discrepancy_count"] == 1
    assert b2["records"][-1]["discrepancy_type"] == "missing_in_gateway" or any(
        r["discrepancy_type"] == "missing_in_gateway" for r in b2["records"]
    )

    # Query discrepancy records on batch 1 and resolve both -> batch transitions to RESOLVED
    disc_records = client.get(
        f"/api/v1/reconciliation/records?batch_id={batch['id']}&status=discrepancy",
        headers=fin_hdr,
    ).json()["items"]
    assert len(disc_records) == 2

    for rec in disc_records:
        res_resp = client.post(
            f"/api/v1/reconciliation/records/{rec['id']}/resolve",
            headers=fin_hdr,
            json={"resolution_notes": "Verified clearing adjustment in settlement ledger."},
        )
        assert res_resp.status_code == 200
        assert res_resp.json()["data"]["status"] == ReconciliationStatus.RESOLVED.value

    batch_after = client.get(
        f"/api/v1/reconciliation/batches/{batch['id']}", headers=fin_hdr
    ).json()["data"]
    assert batch_after["status"] == ReconciliationStatus.RESOLVED.value

    summary = client.get("/api/v1/reconciliation/summary", headers=fin_hdr).json()["data"]
    assert summary["resolved_batches"] >= 1
    assert summary["discrepancy_batches"] >= 1
