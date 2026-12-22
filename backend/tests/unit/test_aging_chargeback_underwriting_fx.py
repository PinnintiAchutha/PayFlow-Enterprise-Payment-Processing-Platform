"""Unit tests for settlement aging, chargeback monitoring, underwriting, and wallet FX."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session

from app.analytics.settlement_aging import (
    SettlementAgingEngine,
    UnsettledReceivableItem,
    classify_aging_bucket,
)
from app.core.constants import Currency, UserRole
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.seeder import EnterpriseSeeder
from app.fraud.chargeback_analytics import (
    ChargebackEventSample,
    ChargebackMonitoringEngine,
    MonitoringTier,
)
from app.merchants.tier_underwriting import (
    MerchantUnderwritingEngine,
    MerchantUnderwritingInput,
    UnderwritingDecision,
)
from app.schemas.auth import RegisterRequest
from app.schemas.wallets import WalletCreateRequest, WalletOperationRequest
from app.services.auth_service import AuthService
from app.wallets.multi_currency_converter import WalletMultiCurrencyConverter
from app.wallets.service import WalletService


def test_settlement_aging_buckets_weighted_dso_and_overdue_flags() -> None:
    """Verify bucket assignment, weighted average age days, and overdue detection."""
    assert classify_aging_bucket(0) == "0_7d"
    assert classify_aging_bucket(7) == "0_7d"
    assert classify_aging_bucket(8) == "8_30d"
    assert classify_aging_bucket(30) == "8_30d"
    assert classify_aging_bucket(31) == "31_60d"
    assert classify_aging_bucket(61) == "61_90d"
    assert classify_aging_bucket(120) == "90_plus_d"

    as_of = date(2026, 12, 22)
    items = [
        UnsettledReceivableItem(
            reference_id="tx_recent",
            merchant_id="m1",
            currency=Currency.USD,
            amount=Decimal("200.00"),
            captured_date=date(2026, 12, 20),  # 2 days -> 0_7d, not overdue
        ),
        UnsettledReceivableItem(
            reference_id="tx_medium",
            merchant_id="m1",
            currency=Currency.USD,
            amount=Decimal("300.00"),
            captured_date=date(2026, 12, 2),  # 20 days -> 8_30d, overdue (> 3d)
            is_disputed=True,
        ),
        UnsettledReceivableItem(
            reference_id="tx_old_95",
            merchant_id="m1",
            currency=Currency.USD,
            amount=Decimal("500.00"),
            captured_date=date(2026, 9, 18),  # 95 days -> 90_plus_d, overdue
            expected_release_date=date(2026, 10, 1),
        ),
        UnsettledReceivableItem(
            reference_id="tx_eur_ignored",
            merchant_id="m1",
            currency=Currency.EUR,
            amount=Decimal("999.00"),
            captured_date=date(2026, 12, 1),
        ),
    ]
    report = SettlementAgingEngine.analyze_receivables(
        items, currency=Currency.USD, as_of=as_of, sla_cutoff_days=3
    )
    assert report.total_open_items == 3
    assert report.total_open_exposure == Decimal("1000.0000")
    assert report.overdue_exposure == Decimal("800.0000")
    assert report.disputed_exposure == Decimal("300.0000")
    assert set(report.overdue_references) == {"tx_medium", "tx_old_95"}
    # (200*2 + 300*20 + 500*95) / 1000 = (400 + 6000 + 47500)/1000 = 53.90
    assert report.weighted_avg_age_days == Decimal("53.90")

    bucket_map = {b.bucket: b for b in report.buckets}
    assert bucket_map["0_7d"].total_amount == Decimal("200.0000")
    assert bucket_map["8_30d"].share_percent == Decimal("30.00")
    assert bucket_map["90_plus_d"].total_amount == Decimal("500.0000")

    with pytest.raises(ValidationError):
        SettlementAgingEngine.analyze_receivables(
            [
                UnsettledReceivableItem(
                    reference_id="future_tx",
                    merchant_id="m1",
                    currency=Currency.USD,
                    amount=Decimal("10.00"),
                    captured_date=date(2026, 12, 25),
                )
            ],
            as_of=as_of,
        )


def test_chargeback_monitoring_program_tiers_and_reason_breakdown() -> None:
    """Exercise healthy, warning, standard, and excessive Visa/Mastercard dispute tiers."""
    healthy_rep = ChargebackMonitoringEngine.evaluate_merchant_month(
        merchant_id="mrc_h",
        total_sales_count=5000,
        total_sales_volume="250000.00",
        disputes=[
            ChargebackEventSample(
                dispute_reference="dsp_1",
                merchant_id="mrc_h",
                reason_code="13.1",
                amount=Decimal("80.00"),
                currency=Currency.USD,
            )
        ],
    )
    assert healthy_rep.monitoring_tier == MonitoringTier.HEALTHY
    assert healthy_rep.estimated_network_fee_penalty == Decimal("0.0000")

    excessive_events = [
        ChargebackEventSample(
            dispute_reference=f"dsp_{i}",
            merchant_id="mrc_bad",
            reason_code="10.4" if i % 2 == 0 else "4837",
            amount=Decimal("100.00"),
            currency=Currency.USD,
        )
        for i in range(60)
    ]
    exc_rep = ChargebackMonitoringEngine.evaluate_merchant_month(
        merchant_id="mrc_bad",
        total_sales_count=2000,  # 60/2000 = 300 bps
        total_sales_volume="150000.00",
        disputes=excessive_events,
    )
    assert exc_rep.monitoring_tier == MonitoringTier.EXCESSIVE_PROGRAM
    assert exc_rep.dispute_count_bps == Decimal("300.00")
    assert exc_rep.fraud_share_percent == Decimal("100.00")
    assert exc_rep.estimated_network_fee_penalty == Decimal("6000.0000")
    assert {b.reason_code for b in exc_rep.reason_breakdown} == {"10.4", "4837"}

    std_events = excessive_events[:30]
    std_rep = ChargebackMonitoringEngine.evaluate_merchant_month(
        merchant_id="mrc_std",
        total_sales_count=3000,  # 30/3000 = 100 bps
        total_sales_volume="200000.00",
        disputes=std_events,
    )
    assert std_rep.monitoring_tier == MonitoringTier.STANDARD_PROGRAM
    assert std_rep.estimated_network_fee_penalty == Decimal("1500.0000")

    warn_events = excessive_events[:12]
    warn_rep = ChargebackMonitoringEngine.evaluate_merchant_month(
        merchant_id="mrc_warn",
        total_sales_count=1600,  # 12/1600 = 75 bps
        total_sales_volume="200000.00",
        disputes=warn_events,
    )
    assert warn_rep.monitoring_tier == MonitoringTier.EARLY_WARNING


def test_merchant_underwriting_engine_all_decision_bands() -> None:
    """Verify prohibited MCC, low-risk auto-approve, reserve sizing & manual review bands."""
    prohibited = MerchantUnderwritingEngine.evaluate(
        MerchantUnderwritingInput(
            merchant_id="mrc_p",
            mcc_code="7995",
            country_code="US",
            months_in_operation=48,
            projected_monthly_volume=Decimal("100000.00"),
            average_ticket_amount=Decimal("200.00"),
        )
    )
    assert prohibited.decision == UnderwritingDecision.DECLINED_PROHIBITED_MCC
    assert prohibited.recommended_reserve_percent == Decimal("100.00")

    low = MerchantUnderwritingEngine.evaluate(
        MerchantUnderwritingInput(
            merchant_id="mrc_low",
            mcc_code="5411",
            country_code="US",
            months_in_operation=48,
            projected_monthly_volume=Decimal("500000.00"),
            average_ticket_amount=Decimal("80.00"),
        )
    )
    assert low.decision == UnderwritingDecision.AUTO_APPROVED
    assert low.recommended_settlement_delay_days == 1
    assert low.recommended_reserve_percent == Decimal("0.00")

    elevated = MerchantUnderwritingEngine.evaluate(
        MerchantUnderwritingInput(
            merchant_id="mrc_el",
            mcc_code="4722",
            country_code="US",
            months_in_operation=3,  # +20 -> 68
            projected_monthly_volume=Decimal("80000.00"),
            average_ticket_amount=Decimal("600.00"),
        )
    )
    assert elevated.decision == UnderwritingDecision.APPROVED_WITH_RESERVE
    assert elevated.recommended_reserve_percent == Decimal("10.00")

    manual = MerchantUnderwritingEngine.evaluate(
        MerchantUnderwritingInput(
            merchant_id="mrc_man",
            mcc_code="4722",
            country_code="US",
            months_in_operation=2,
            projected_monthly_volume=Decimal("250000.00"),
            average_ticket_amount=Decimal("3000.00"),
            prior_chargeback_bps=Decimal("110.00"),
            kyc_documents_verified=False,
        )
    )
    assert manual.decision == UnderwritingDecision.MANUAL_UNDERWRITING_REQUIRED
    assert manual.recommended_settlement_delay_days == 14


def test_wallet_multi_currency_converter_quote_lock_execution_and_guards(
    db_session: Session,
) -> None:
    """Exercise locked FX wallet conversion end-to-end including replay & slippage guards."""
    EnterpriseSeeder(db_session).seed_all()
    auth = AuthService(db_session)
    user, _ = auth.register_user(
        RegisterRequest(
            email="wfx_unit@example.com",
            username="wfx_unit",
            password="WalletFX!2026",
            full_name="FX Unit User",
        )
    )
    wsvc = WalletService(db_session)
    roles = frozenset({UserRole.CUSTOMER.value})
    usd_w = wsvc.create_wallet(
        owner_user_id=user.id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.USD, wallet_type="customer"),
    )
    eur_w = wsvc.create_wallet(
        owner_user_id=user.id,
        actor_roles=roles,
        payload=WalletCreateRequest(currency=Currency.EUR, wallet_type="customer"),
    )
    wsvc.credit_wallet(
        usd_w.id,
        WalletOperationRequest(amount=Decimal("500.00"), description="Initial deposit"),
        actor_id=user.id,
        actor_roles=roles,
    )

    conv = WalletMultiCurrencyConverter()
    # Slippage guard blocks unattainable floor
    with pytest.raises(ValidationError):
        conv.create_quote_lock(
            db_session,
            owner_user_id=user.id,
            source_wallet_id=usd_w.id,
            target_wallet_id=eur_w.id,
            source_amount="100.00",
            min_target_amount="500.00",
        )

    locked = conv.create_quote_lock(
        db_session,
        owner_user_id=user.id,
        source_wallet_id=usd_w.id,
        target_wallet_id=eur_w.id,
        source_amount="100.00",
        spread_bps=50,
    )
    receipt = conv.execute_locked_quote(
        db_session,
        quote_reference=locked.quote_reference,
        actor_user_id=user.id,
    )
    assert receipt.debited_source_amount == Decimal("100.0000")
    assert receipt.credited_target_amount > Decimal("80.0000")
    assert wsvc.wallets.get_or_404(usd_w.id).available_balance == Decimal("400.0000")
    assert wsvc.wallets.get_or_404(eur_w.id).available_balance == receipt.credited_target_amount

    # Replay execution rejected cleanly
    with pytest.raises(ConflictError):
        conv.execute_locked_quote(
            db_session,
            quote_reference=locked.quote_reference,
            actor_user_id=user.id,
        )

    # Expired quote rejected cleanly
    locked2 = conv.create_quote_lock(
        db_session,
        owner_user_id=user.id,
        source_wallet_id=usd_w.id,
        target_wallet_id=eur_w.id,
        source_amount="50.00",
    )
    with pytest.raises(ConflictError):
        conv.execute_locked_quote(
            db_session,
            quote_reference=locked2.quote_reference,
            actor_user_id=user.id,
            now=datetime.now(UTC) + timedelta(minutes=30),
        )
    with pytest.raises(NotFoundError):
        conv.execute_locked_quote(
            db_session,
            quote_reference="fxq_missing_000",
            actor_user_id=user.id,
        )
