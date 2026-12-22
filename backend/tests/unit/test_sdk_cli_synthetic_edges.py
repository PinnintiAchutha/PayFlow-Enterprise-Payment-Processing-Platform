"""Unit & ASGI-transport integration tests for PayFlow SDK, CLI, and simulation tools."""

import io
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.cli.payflow_cli import run_cli
from app.core.config import Settings
from app.core.constants import Currency, UserRole
from app.core.seeder import EnterpriseSeeder
from app.schemas.auth import LoginRequest, RegisterRequest
from app.sdk.client import PayFlowClient
from app.sdk.exceptions import PayFlowSDKAPIError, PayFlowSDKAuthError
from app.services.auth_service import AuthService
from app.simulation.benchmarks import BenchmarkSuite
from app.simulation.workload import SyntheticWorkloadGenerator


def test_payflow_sdk_end_to_end_and_error_translation(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    """Drive merchant -> wallet -> payment -> refund -> PDF flow via PayFlowClient."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()

    with PayFlowClient(http_client=client) as sdk:
        # Unauthenticated call raises typed PayFlowSDKAuthError
        with pytest.raises(PayFlowSDKAuthError) as auth_exc:
            sdk.me()
        assert auth_exc.value.status_code == 401

        # Create admin directly to approve merchant verification
        auth_svc = AuthService(db_session, settings=test_settings)
        admin_user, _ = auth_svc.register_user(
            RegisterRequest(
                email="sdk_admin@example.com",
                username="sdk_admin",
                password="AdminPass!2026",
                full_name="SDK Admin",
            )
        )
        auth_svc.assign_role(
            target_user_id=admin_user.id,
            role_name=UserRole.SUPER_ADMIN,
            actor_id=admin_user.id,
        )

        # Register merchant owner via SDK
        sdk.register(
            email="sdk_merchant@example.com",
            username="sdk_merchant",
            password="MerchPass!2026",
            full_name="SDK Merchant Owner",
            account_type="merchant",
        )
        me = sdk.me()
        assert me["username"] == "sdk_merchant"

        merch = sdk.register_merchant(
            business_name="SDK Commerce Ltd",
            legal_name="SDK Commerce Legal Ltd",
            registration_number="SDK-REG-9901",
            business_category="software",
            support_email="support@sdkcommerce.example.com",
        )
        submitted = sdk.submit_merchant_verification(merch["id"], notes="KYC bundle uploaded")
        assert submitted["status"] == "under_review"

        # Switch SDK session to admin to approve merchant & export PDF
        sdk.login(identifier="sdk_admin", password="AdminPass!2026")
        approved = sdk.review_merchant_verification(
            merch["id"], decision="approve", notes="Approved by SDK admin"
        )
        assert approved["status"] == "verified"

        # Switch to customer, create/credit wallet, pay, refund
        sdk.register(
            email="sdk_buyer@example.com",
            username="sdk_buyer",
            password="BuyerPass!2026",
            full_name="SDK Buyer",
            account_type="customer",
        )
        wal = sdk.create_wallet(currency="USD")
        credited = sdk.credit_wallet(wal["id"], amount=Decimal("500.00"), description="Topup")
        assert Decimal(str(credited["balance_after"])) == Decimal("500.0000")

        pay = sdk.initiate_payment(
            merchant_id=merch["id"],
            amount="120.00",
            currency="USD",
            idempotency_key="sdk-idem-key-0001",
        )
        assert pay["status"] == "captured"

        # Duplicate nonexistent payment refund raises PayFlowSDKAPIError
        with pytest.raises(PayFlowSDKAPIError) as api_exc:
            sdk.create_refund(payment_id="00000000-0000-0000-0000-000000000000", reason="bad")
        assert api_exc.value.status_code == 404

        sdk.login(identifier="sdk_admin", password="AdminPass!2026")
        ref = sdk.create_refund(payment_id=pay["id"], amount="20.00", reason="Partial adjust")
        assert Decimal(str(ref["amount"])) == Decimal("20.0000")

        pdf_bytes = sdk.export_executive_pdf()
        assert pdf_bytes.startswith(b"%PDF")

    # Independent SDK client with explicit auth_svc login verification
    _, adm_tok = auth_svc.login(
        LoginRequest(email_or_username="sdk_admin", password="AdminPass!2026")
    )
    with PayFlowClient(access_token=adm_tok.access_token, http_client=client) as bearer_sdk:
        assert bearer_sdk.me()["username"] == "sdk_admin"


def test_payflow_cli_subcommands(db_session: Session) -> None:
    """Exercise every administrative CLI subcommand cleanly against SQLite session."""
    SyntheticWorkloadGenerator(db_session, seed=77).generate(
        merchant_count=1,
        customer_count=1,
        payments_per_customer=1,
    )
    for cmd in [
        ["seed"],
        ["verify-audit"],
        ["verify-ledger"],
        ["trial-balance", "--currency", Currency.USD.value],
        ["balance-sheet", "--currency", Currency.USD.value],
        ["income-statement", "--currency", Currency.USD.value],
        ["settlement-sweep"],
        ["reconciliation-sweep", "--lookback-hours", "12"],
        ["retention-purge"],
    ]:
        buf = io.StringIO()
        code = run_cli(cmd, session=db_session, stdout=buf)
        assert code == 0, f"CLI command {cmd} failed with output: {buf.getvalue()}"
        parsed = json.loads(buf.getvalue())
        assert isinstance(parsed, dict)


def test_synthetic_workload_and_benchmarks(db_session: Session, test_settings: Settings) -> None:
    """Run synthetic financial ledger simulation and micro-benchmark latency suite."""
    EnterpriseSeeder(db_session, settings=test_settings).seed_all()
    sim = SyntheticWorkloadGenerator(db_session, seed=42).generate(
        merchant_count=2,
        customer_count=3,
        payments_per_customer=2,
    )
    assert sim.merchants_created == 2
    assert sim.customers_created == 3
    assert sim.payments_processed == 6
    assert sim.invariants_passed is True

    metrics = BenchmarkSuite.run_standard_suite(iterations=20)
    assert len(metrics) == 3
    assert all(m.ops_per_second > 0 for m in metrics)
    assert {m.name for m in metrics} == {
        "decimal_quantize_usd",
        "fx_cross_quote_eur_jpy",
        "cache_get_json_hit",
    }
