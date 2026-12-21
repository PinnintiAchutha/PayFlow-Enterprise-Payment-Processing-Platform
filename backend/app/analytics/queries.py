"""Cross-database analytics query builder using Decimal-safe aggregation."""

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    PaymentStatus,
    RefundStatus,
    SettlementStatus,
    TransactionStatus,
    TransactionType,
)
from app.core.money import quantize_amount
from app.models.finance_compliance import Settlement
from app.models.payments_wallets import Payment, Refund, Transaction
from app.models.users_merchants import Merchant
from app.schemas.analytics import (
    DailyPaymentPoint,
    DailyPaymentReportResponse,
    MerchantPerformanceReportResponse,
    MerchantPerformanceRow,
    MethodSuccessMetric,
    MonthlyTransactionPoint,
    MonthlyTransactionReportResponse,
    PaymentSuccessRateResponse,
    RefundAnalyticsResponse,
)

_SUCCESS_PAYMENT_STATUSES = frozenset(
    {
        PaymentStatus.CAPTURED.value,
        PaymentStatus.PARTIALLY_REFUNDED.value,
        PaymentStatus.REFUNDED.value,
    }
)


def _to_utc_date(dt: datetime) -> date:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC).date()
    return dt.astimezone(UTC).date()


def _pct(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        return Decimal("0.00")
    return quantize_amount((Decimal(numerator) / Decimal(denominator)) * Decimal("100"))


def _money_pct(numerator: Decimal, denominator: Decimal) -> Decimal:
    if denominator <= Decimal("0"):
        return Decimal("0.00")
    return quantize_amount((numerator / denominator) * Decimal("100"))


class AnalyticsQueryEngine:
    """Computes daily, monthly, merchant, refund, and method-approval analytics."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def get_daily_payment_report(
        self,
        *,
        date_from: date,
        date_to: date,
        merchant_id: str | None = None,
    ) -> DailyPaymentReportResponse:
        """Build day-by-day payment and refund metrics over ``[date_from, date_to]``."""
        start_dt = datetime.combine(date_from, time.min, tzinfo=UTC)
        end_dt = datetime.combine(date_to, time.max, tzinfo=UTC)

        pay_stmt = select(Payment).where(
            Payment.is_deleted.is_(False),
            Payment.created_at >= start_dt,
            Payment.created_at <= end_dt,
        )
        ref_stmt = select(Refund).where(
            Refund.created_at >= start_dt,
            Refund.created_at <= end_dt,
        )
        if merchant_id is not None:
            pay_stmt = pay_stmt.where(Payment.merchant_id == merchant_id)
            ref_stmt = ref_stmt.where(Refund.merchant_id == merchant_id)

        payments = list(self.session.execute(pay_stmt).scalars().all())
        refunds = list(self.session.execute(ref_stmt).scalars().all())

        daily_pay: dict[date, list[Payment]] = defaultdict(list)
        for p in payments:
            daily_pay[_to_utc_date(p.created_at)].append(p)

        daily_ref: dict[date, list[Refund]] = defaultdict(list)
        for r in refunds:
            daily_ref[_to_utc_date(r.created_at)].append(r)

        points: list[DailyPaymentPoint] = []
        total_payments = 0
        total_successful = 0
        total_gross = Decimal("0.0000")
        total_fees = Decimal("0.0000")
        total_refund_vol = Decimal("0.0000")

        cursor = date_from
        while cursor <= date_to:
            day_pays = daily_pay.get(cursor, [])
            day_refs = daily_ref.get(cursor, [])

            succ = [p for p in day_pays if p.status in _SUCCESS_PAYMENT_STATUSES]
            fail = [p for p in day_pays if p.status == PaymentStatus.FAILED.value]
            comp_refs = [r for r in day_refs if r.status == RefundStatus.COMPLETED.value]

            gross = sum((p.captured_amount for p in succ), start=Decimal("0.0000"))
            fees = sum((p.fee_amount for p in succ), start=Decimal("0.0000"))
            net = sum((p.net_amount for p in succ), start=Decimal("0.0000"))
            ref_vol = sum((r.amount for r in comp_refs), start=Decimal("0.0000"))

            total_payments += len(day_pays)
            total_successful += len(succ)
            total_gross += gross
            total_fees += fees
            total_refund_vol += ref_vol

            points.append(
                DailyPaymentPoint(
                    report_date=cursor,
                    total_payments=len(day_pays),
                    successful_payments=len(succ),
                    failed_payments=len(fail),
                    gross_volume=quantize_amount(gross),
                    fee_revenue=quantize_amount(fees),
                    net_volume=quantize_amount(net),
                    refund_count=len(comp_refs),
                    refund_volume=quantize_amount(ref_vol),
                    success_rate_percent=_pct(len(succ), len(day_pays)),
                )
            )
            cursor += timedelta(days=1)

        return DailyPaymentReportResponse(
            date_from=date_from,
            date_to=date_to,
            merchant_id=merchant_id,
            total_payments=total_payments,
            total_gross_volume=quantize_amount(total_gross),
            total_fee_revenue=quantize_amount(total_fees),
            total_refund_volume=quantize_amount(total_refund_vol),
            average_success_rate_percent=_pct(total_successful, total_payments),
            days=points,
        )

    def get_monthly_transaction_report(
        self,
        *,
        months: int = 6,
        merchant_id: str | None = None,
    ) -> MonthlyTransactionReportResponse:
        """Aggregate transaction, fee, refund, and settlement activity by YYYY-MM month."""
        now = datetime.now(UTC)
        month_keys: list[str] = []
        year = now.year
        month = now.month
        for _ in range(months):
            month_keys.append(f"{year:04d}-{month:02d}")
            month -= 1
            if month == 0:
                month = 12
                year -= 1
        month_keys.reverse()

        first_ym = month_keys[0]
        start_year, start_month = int(first_ym[:4]), int(first_ym[5:7])
        start_dt = datetime(start_year, start_month, 1, tzinfo=UTC)

        tx_stmt = select(Transaction).where(Transaction.created_at >= start_dt)
        stl_stmt = select(Settlement).where(
            Settlement.status == SettlementStatus.SETTLED.value,
            Settlement.created_at >= start_dt,
        )
        if merchant_id is not None:
            tx_stmt = tx_stmt.where(Transaction.merchant_id == merchant_id)
            stl_stmt = stl_stmt.where(Settlement.merchant_id == merchant_id)

        txs = list(self.session.execute(tx_stmt).scalars().all())
        settlements = list(self.session.execute(stl_stmt).scalars().all())

        tx_by_month: dict[str, list[Transaction]] = defaultdict(list)
        for tx in txs:
            d = _to_utc_date(tx.created_at)
            tx_by_month[f"{d.year:04d}-{d.month:02d}"].append(tx)

        stl_by_month: dict[str, list[Settlement]] = defaultdict(list)
        for stl in settlements:
            d = _to_utc_date(stl.created_at)
            stl_by_month[f"{d.year:04d}-{d.month:02d}"].append(stl)

        series: list[MonthlyTransactionPoint] = []
        total_tx = 0
        total_pay_vol = Decimal("0.0000")
        total_fee_vol = Decimal("0.0000")
        total_ref_vol = Decimal("0.0000")

        for ym in month_keys:
            m_txs = tx_by_month.get(ym, [])
            m_stls = stl_by_month.get(ym, [])
            comp_pays = [
                t
                for t in m_txs
                if t.transaction_type == TransactionType.PAYMENT.value
                and t.status == TransactionStatus.COMPLETED.value
            ]
            comp_refs = [
                t
                for t in m_txs
                if t.transaction_type == TransactionType.REFUND.value
                and t.status == TransactionStatus.COMPLETED.value
            ]
            pay_gross = sum((t.amount for t in comp_pays), start=Decimal("0.0000"))
            fees = sum((t.fee_amount for t in comp_pays), start=Decimal("0.0000"))
            ref_vol = sum((t.amount for t in comp_refs), start=Decimal("0.0000"))
            stl_vol = sum((s.net_payout_amount for s in m_stls), start=Decimal("0.0000"))

            total_tx += len(m_txs)
            total_pay_vol += pay_gross
            total_fee_vol += fees
            total_ref_vol += ref_vol

            series.append(
                MonthlyTransactionPoint(
                    month=ym,
                    total_transactions=len(m_txs),
                    completed_payments_count=len(comp_pays),
                    payment_gross_volume=quantize_amount(pay_gross),
                    fee_volume=quantize_amount(fees),
                    refund_volume=quantize_amount(ref_vol),
                    settled_payout_volume=quantize_amount(stl_vol),
                )
            )

        return MonthlyTransactionReportResponse(
            months_included=months,
            merchant_id=merchant_id,
            total_transactions=total_tx,
            total_payment_volume=quantize_amount(total_pay_vol),
            total_fee_volume=quantize_amount(total_fee_vol),
            total_refund_volume=quantize_amount(total_ref_vol),
            monthly_series=series,
        )

    def get_merchant_performance(
        self,
        *,
        merchant_id: str | None = None,
        limit: int = 50,
    ) -> MerchantPerformanceReportResponse:
        """Rank merchants by gross volume alongside approval and refund ratios."""
        merch_stmt = select(Merchant).where(Merchant.is_deleted.is_(False))
        if merchant_id is not None:
            merch_stmt = merch_stmt.where(Merchant.id == merchant_id)
        merchants = list(self.session.execute(merch_stmt).scalars().all())

        pay_stmt = select(Payment).where(Payment.is_deleted.is_(False))
        ref_stmt = select(Refund).where(Refund.status == RefundStatus.COMPLETED.value)
        if merchant_id is not None:
            pay_stmt = pay_stmt.where(Payment.merchant_id == merchant_id)
            ref_stmt = ref_stmt.where(Refund.merchant_id == merchant_id)

        pays_by_merch: dict[str, list[Payment]] = defaultdict(list)
        for p in self.session.execute(pay_stmt).scalars().all():
            pays_by_merch[p.merchant_id].append(p)

        refs_by_merch: dict[str, list[Refund]] = defaultdict(list)
        for r in self.session.execute(ref_stmt).scalars().all():
            refs_by_merch[r.merchant_id].append(r)

        rows: list[MerchantPerformanceRow] = []
        grand_gross = Decimal("0.0000")

        for merch in merchants:
            m_pays = pays_by_merch.get(merch.id, [])
            m_refs = refs_by_merch.get(merch.id, [])
            succ = [p for p in m_pays if p.status in _SUCCESS_PAYMENT_STATUSES]
            fail = [p for p in m_pays if p.status == PaymentStatus.FAILED.value]

            gross = sum((p.captured_amount for p in succ), start=Decimal("0.0000"))
            fees = sum((p.fee_amount for p in succ), start=Decimal("0.0000"))
            net = sum((p.net_amount for p in succ), start=Decimal("0.0000"))
            ref_vol = sum((r.amount for r in m_refs), start=Decimal("0.0000"))
            grand_gross += gross

            rows.append(
                MerchantPerformanceRow(
                    merchant_id=merch.id,
                    merchant_code=merch.merchant_code,
                    business_name=merch.business_name,
                    status=merch.status,
                    total_payments=len(m_pays),
                    successful_payments=len(succ),
                    failed_payments=len(fail),
                    success_rate_percent=_pct(len(succ), len(m_pays)),
                    gross_volume=quantize_amount(gross),
                    fee_volume=quantize_amount(fees),
                    net_volume=quantize_amount(net),
                    refund_count=len(m_refs),
                    refund_volume=quantize_amount(ref_vol),
                    refund_rate_percent=_money_pct(ref_vol, gross),
                )
            )

        rows.sort(key=lambda row: row.gross_volume, reverse=True)
        return MerchantPerformanceReportResponse(
            total_merchants=len(rows),
            total_gross_volume=quantize_amount(grand_gross),
            merchants=rows[:limit],
        )

    def get_refund_analytics(self, *, merchant_id: str | None = None) -> RefundAnalyticsResponse:
        """Analyze full/partial refund mix, rejections, and ratio to captured sales."""
        ref_stmt = select(Refund)
        pay_stmt = select(Payment).where(
            Payment.is_deleted.is_(False),
            Payment.status.in_(_SUCCESS_PAYMENT_STATUSES),
        )
        if merchant_id is not None:
            ref_stmt = ref_stmt.where(Refund.merchant_id == merchant_id)
            pay_stmt = pay_stmt.where(Payment.merchant_id == merchant_id)

        refunds = list(self.session.execute(ref_stmt).scalars().all())
        payments = list(self.session.execute(pay_stmt).scalars().all())

        completed = [r for r in refunds if r.status == RefundStatus.COMPLETED.value]
        requested = [r for r in refunds if r.status == RefundStatus.REQUESTED.value]
        rejected = [r for r in refunds if r.status == RefundStatus.REJECTED.value]
        partial = [r for r in completed if r.is_partial]
        full = [r for r in completed if not r.is_partial]

        ref_sum = sum((r.amount for r in completed), start=Decimal("0.0000"))
        gross_sum = sum((p.captured_amount for p in payments), start=Decimal("0.0000"))
        avg_ref = (
            quantize_amount(ref_sum / Decimal(len(completed)))
            if completed
            else Decimal("0.00")
        )

        return RefundAnalyticsResponse(
            merchant_id=merchant_id,
            total_refunds=len(refunds),
            completed_refunds=len(completed),
            requested_refunds=len(requested),
            rejected_refunds=len(rejected),
            partial_refunds_count=len(partial),
            full_refunds_count=len(full),
            total_refund_amount=quantize_amount(ref_sum),
            average_refund_amount=avg_ref,
            refund_to_gross_ratio_percent=_money_pct(ref_sum, gross_sum),
        )

    def get_payment_success_rate(
        self,
        *,
        merchant_id: str | None = None,
    ) -> PaymentSuccessRateResponse:
        """Compute payment approval funnel segmented by payment method."""
        stmt = select(Payment).where(Payment.is_deleted.is_(False))
        if merchant_id is not None:
            stmt = stmt.where(Payment.merchant_id == merchant_id)
        payments = list(self.session.execute(stmt).scalars().all())

        by_method: dict[str, list[Payment]] = defaultdict(list)
        for p in payments:
            by_method[p.payment_method].append(p)

        metrics: list[MethodSuccessMetric] = []
        overall_succ = 0
        for method, rows in sorted(by_method.items()):
            succ = [p for p in rows if p.status in _SUCCESS_PAYMENT_STATUSES]
            fail = [p for p in rows if p.status == PaymentStatus.FAILED.value]
            canc = [p for p in rows if p.status == PaymentStatus.CANCELLED.value]
            vol = sum((p.captured_amount for p in succ), start=Decimal("0.0000"))
            overall_succ += len(succ)
            metrics.append(
                MethodSuccessMetric(
                    payment_method=method,
                    total_attempts=len(rows),
                    successful_attempts=len(succ),
                    failed_attempts=len(fail),
                    cancelled_attempts=len(canc),
                    success_rate_percent=_pct(len(succ), len(rows)),
                    captured_volume=quantize_amount(vol),
                )
            )

        return PaymentSuccessRateResponse(
            merchant_id=merchant_id,
            overall_attempts=len(payments),
            overall_successful=overall_succ,
            overall_success_rate_percent=_pct(overall_succ, len(payments)),
            by_method=metrics,
        )
