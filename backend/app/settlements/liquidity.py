"""Multi-currency treasury liquidity projection and settlement coverage analysis."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
    WalletStatus,
)
from app.core.money import quantize_amount
from app.models.finance_compliance import Settlement
from app.models.payments_wallets import Transaction, Wallet
from app.payments.fx_engine import SimulatedFXRateEngine


@dataclass(frozen=True, slots=True)
class CurrencyLiquidityPosition:
    """Single-currency clearing obligations and wallet float snapshot."""

    currency: Currency
    scheduled_settlement_obligations: Decimal
    unsettled_accrued_net: Decimal
    active_wallet_float: Decimal
    total_obligations: Decimal
    net_buffer_ratio_percent: Decimal


@dataclass(frozen=True, slots=True)
class TreasuryForecastReport:
    """Consolidated treasury obligations converted into reporting currency via FX engine."""

    reporting_currency: Currency
    total_obligations_reporting: Decimal
    total_wallet_float_reporting: Decimal
    currencies_with_exposure: int
    positions: list[CurrencyLiquidityPosition] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)


class TreasuryLiquidityForecaster:
    """Computes merchant settlement obligations and customer wallet liquidity exposure."""

    def __init__(
        self,
        session: Session,
        *,
        fx_engine: SimulatedFXRateEngine | None = None,
    ) -> None:
        self.session = session
        self.fx = fx_engine or SimulatedFXRateEngine()

    def build_forecast(
        self,
        *,
        reporting_currency: Currency = Currency.USD,
        warning_obligation_threshold: Decimal = Decimal("100000.00"),
    ) -> TreasuryForecastReport:
        """Aggregate scheduled payouts, unsettled accrual net, and wallet liabilities."""
        pending_stl_statuses = (
            SettlementStatus.SCHEDULED.value,
            SettlementStatus.RETRYING.value,
            SettlementStatus.PROCESSING.value,
        )
        settlements = list(
            self.session.execute(
                select(Settlement).where(Settlement.status.in_(pending_stl_statuses))
            ).scalars().all()
        )
        unsettled_txs = list(
            self.session.execute(
                select(Transaction).where(
                    Transaction.settled.is_(False),
                    Transaction.status == TransactionStatus.COMPLETED.value,
                    Transaction.transaction_type.in_(
                        [TransactionType.PAYMENT.value, TransactionType.REFUND.value]
                    ),
                )
            ).scalars().all()
        )
        wallets = list(
            self.session.execute(
                select(Wallet).where(Wallet.status == WalletStatus.ACTIVE.value)
            ).scalars().all()
        )

        stl_by_curr: dict[Currency, Decimal] = defaultdict(lambda: Decimal("0.00"))
        unsettled_by_curr: dict[Currency, Decimal] = defaultdict(lambda: Decimal("0.00"))
        wallet_by_curr: dict[Currency, Decimal] = defaultdict(lambda: Decimal("0.00"))

        for stl in settlements:
            stl_by_curr[Currency(stl.currency)] += stl.net_payout_amount

        for tx in unsettled_txs:
            curr = Currency(tx.currency)
            if tx.transaction_type == TransactionType.PAYMENT.value:
                unsettled_by_curr[curr] += tx.net_amount
            else:
                unsettled_by_curr[curr] -= tx.amount

        for wallet in wallets:
            wallet_by_curr[Currency(wallet.currency)] += (
                wallet.available_balance + wallet.pending_balance
            )

        active_currencies = sorted(
            set(stl_by_curr) | set(unsettled_by_curr) | set(wallet_by_curr),
            key=lambda c: c.value,
        )

        positions: list[CurrencyLiquidityPosition] = []
        obligation_map: dict[Currency, Decimal] = {}
        alerts: list[str] = []

        for curr in active_currencies:
            sched = quantize_amount(stl_by_curr.get(curr, Decimal("0")), curr)
            unsettled = quantize_amount(
                max(Decimal("0"), unsettled_by_curr.get(curr, Decimal("0"))),
                curr,
            )
            w_float = quantize_amount(wallet_by_curr.get(curr, Decimal("0")), curr)
            total_ob = quantize_amount(sched + unsettled, curr)
            obligation_map[curr] = total_ob

            ratio = (
                quantize_amount((w_float / total_ob) * Decimal("100"))
                if total_ob > Decimal("0")
                else Decimal("100.00")
            )
            positions.append(
                CurrencyLiquidityPosition(
                    currency=curr,
                    scheduled_settlement_obligations=sched,
                    unsettled_accrued_net=unsettled,
                    active_wallet_float=w_float,
                    total_obligations=total_ob,
                    net_buffer_ratio_percent=ratio,
                )
            )

        total_ob_rep = self.fx.consolidate_to_reporting_currency(
            obligation_map,
            reporting_currency=reporting_currency,
        )
        total_wallet_rep = self.fx.consolidate_to_reporting_currency(
            wallet_by_curr,
            reporting_currency=reporting_currency,
        )

        if total_ob_rep >= warning_obligation_threshold:
            alerts.append(
                f"Total settlement obligations ({total_ob_rep} {reporting_currency.value}) "
                f"meet or exceed threshold ({warning_obligation_threshold})."
            )

        return TreasuryForecastReport(
            reporting_currency=reporting_currency,
            total_obligations_reporting=total_ob_rep,
            total_wallet_float_reporting=total_wallet_rep,
            currencies_with_exposure=len(positions),
            positions=positions,
            alerts=alerts,
        )
