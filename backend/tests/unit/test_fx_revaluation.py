"""Unit tests for Multi-Currency Treasury FX Revaluation & Balanced Journal Generation."""

from decimal import Decimal

import pytest

from app.core.constants import Currency, LedgerDirection
from app.core.exceptions import ValidationError
from app.ledger.fx_revaluation import CurrencyHoldingPosition, FXRevaluationEngine
from app.payments.fx_engine import FXRateRegistry


def test_fx_revaluation_unrealized_gain_loss_and_double_entry_balance() -> None:
    """Verify positive/negative FX revaluation adjustments balance debits == credits."""
    registry = FXRateRegistry(
        {
            Currency.EUR: Decimal("0.800000"),  # 1 EUR = 1.25 USD
            Currency.GBP: Decimal("0.800000"),  # 1 GBP = 1.25 USD
        }
    )
    engine = FXRevaluationEngine(registry=registry)

    positions = [
        CurrencyHoldingPosition(
            currency=Currency.EUR,
            foreign_amount=Decimal("1000.00"),
            historical_usd_cost=Decimal("1100.00"),  # current=1250.00 -> +150.00 gain
            account_code="ASSET_PLATFORM_CLEARING_EUR",
        ),
        CurrencyHoldingPosition(
            currency=Currency.GBP,
            foreign_amount=Decimal("800.00"),
            historical_usd_cost=Decimal("1050.00"),  # current=1000.00 -> -50.00 loss
            account_code="ASSET_PLATFORM_CLEARING_GBP",
        ),
        CurrencyHoldingPosition(
            currency=Currency.USD,
            foreign_amount=Decimal("500.00"),
            historical_usd_cost=Decimal("500.00"),  # 0.00 variance -> no journal lines
            account_code="ASSET_PLATFORM_CLEARING_USD",
        ),
    ]

    batch = engine.revalue_positions(positions, reporting_currency=Currency.USD)
    assert batch.is_balanced is True
    assert batch.net_unrealized_pnl == Decimal("100.00")
    assert len(batch.lines) == 3
    assert len(batch.journal_lines) == 4  # 2 lines for EUR gain, 2 lines for GBP loss

    debits = sum(
        (j.amount for j in batch.journal_lines if j.direction == LedgerDirection.DEBIT),
        start=Decimal("0.00"),
    )
    credits = sum(
        (j.amount for j in batch.journal_lines if j.direction == LedgerDirection.CREDIT),
        start=Decimal("0.00"),
    )
    assert debits == credits == Decimal("200.00")


def test_fx_revaluation_rejects_negative_holdings() -> None:
    """Reject negative foreign currency carrying balances safely."""
    engine = FXRevaluationEngine()
    with pytest.raises(ValidationError, match="negative"):
        engine.revalue_positions(
            [
                CurrencyHoldingPosition(
                    currency=Currency.EUR,
                    foreign_amount=Decimal("-10.00"),
                    historical_usd_cost=Decimal("0.00"),
                    account_code="ASSET_EUR",
                )
            ]
        )
