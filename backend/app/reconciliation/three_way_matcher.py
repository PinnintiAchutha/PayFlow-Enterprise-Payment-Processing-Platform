"""Three-way financial reconciliation comparing Internal Ledger, Gateway Feed & Bank Deposit."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount


class ThreeWayStatus(StrEnum):
    """Status of a three-way settlement clearing item."""

    FULLY_RECONCILED = "fully_reconciled"
    GATEWAY_VARIANCE = "gateway_variance"
    BANK_DEPOSIT_SHORTFALL = "bank_deposit_shortfall"
    UNFUNDED_IN_BANK = "unfunded_in_bank"
    MISSING_IN_GATEWAY = "missing_in_gateway"


@dataclass(frozen=True, slots=True)
class ThreeWayRecordInput:
    """Single settlement batch or transaction amounts across three accounting sources."""

    reference_id: str
    currency: Currency
    internal_net_expected: Decimal
    gateway_reported_net: Decimal | None
    bank_statement_settled: Decimal | None


@dataclass(frozen=True, slots=True)
class ThreeWayFinding:
    """Line-by-line three-way match result quantifying internal/gateway/bank deltas."""

    reference_id: str
    currency: Currency
    status: ThreeWayStatus
    internal_net: Decimal
    gateway_net: Decimal
    bank_settled: Decimal
    gateway_delta: Decimal
    bank_delta: Decimal
    notes: str


@dataclass(frozen=True, slots=True)
class ThreeWayReconciliationReport:
    """Summary metrics and exception details for a three-way financial tie-out."""

    report_reference: str
    currency: Currency
    total_checked: int
    reconciled_count: int
    exception_count: int
    total_internal_net: Decimal
    total_gateway_net: Decimal
    total_bank_settled: Decimal
    net_unexplained_bank_variance: Decimal
    generated_at: datetime
    findings: list[ThreeWayFinding] = field(default_factory=list)


class ThreeWayReconciliationEngine:
    """Reconciles PayFlow internal net payables against simulated gateway & bank deposits."""

    def __init__(self, *, tolerance: Decimal = Decimal("0.01")) -> None:
        if tolerance < Decimal("0"):
            raise ValidationError("Reconciliation tolerance cannot be negative.")
        self.tolerance = tolerance

    def reconcile(
        self,
        records: list[ThreeWayRecordInput],
        *,
        currency: Currency = Currency.USD,
        now: datetime | None = None,
    ) -> ThreeWayReconciliationReport:
        """Execute three-way tie-out across internal, gateway, and bank deposit figures."""
        if not records:
            raise ValidationError("At least one record is required for three-way tie-out.")

        findings: list[ThreeWayFinding] = []
        tot_int = Decimal("0")
        tot_gw = Decimal("0")
        tot_bnk = Decimal("0")
        ok_cnt = 0

        for item in records:
            if item.currency != currency:
                raise ValidationError(
                    f"Currency mismatch for '{item.reference_id}': "
                    f"expected {currency.value}, got {item.currency.value}."
                )
            exp_int = quantize_amount(item.internal_net_expected, currency)
            gw_val = (
                quantize_amount(item.gateway_reported_net, currency)
                if item.gateway_reported_net is not None
                else None
            )
            bnk_val = (
                quantize_amount(item.bank_statement_settled, currency)
                if item.bank_statement_settled is not None
                else None
            )

            gw_num = gw_val if gw_val is not None else quantize_amount(Decimal("0"), currency)
            bnk_num = bnk_val if bnk_val is not None else quantize_amount(Decimal("0"), currency)
            tot_int = quantize_amount(tot_int + exp_int, currency)
            tot_gw = quantize_amount(tot_gw + gw_num, currency)
            tot_bnk = quantize_amount(tot_bnk + bnk_num, currency)

            gw_delta = quantize_amount(gw_num - exp_int, currency)
            bnk_delta = quantize_amount(bnk_num - gw_num, currency)

            if gw_val is None:
                status = ThreeWayStatus.MISSING_IN_GATEWAY
                note = "Gateway clearing report missing expected reference."
            elif bnk_val is None:
                status = ThreeWayStatus.UNFUNDED_IN_BANK
                note = "Gateway cleared item but corresponding bank deposit not yet received."
            elif abs(gw_delta) > self.tolerance:
                status = ThreeWayStatus.GATEWAY_VARIANCE
                note = f"Internal vs gateway net variance of {gw_delta} {currency.value}."
            elif abs(bnk_delta) > self.tolerance:
                status = ThreeWayStatus.BANK_DEPOSIT_SHORTFALL
                note = f"Gateway vs bank deposit variance of {bnk_delta} {currency.value}."
            else:
                status = ThreeWayStatus.FULLY_RECONCILED
                note = "Three-way tie-out matched within tolerance."
                ok_cnt += 1

            findings.append(
                ThreeWayFinding(
                    reference_id=item.reference_id,
                    currency=currency,
                    status=status,
                    internal_net=exp_int,
                    gateway_net=gw_num,
                    bank_settled=bnk_num,
                    gateway_delta=gw_delta,
                    bank_delta=bnk_delta,
                    notes=note,
                )
            )

        return ThreeWayReconciliationReport(
            report_reference=generate_reference("twr"),
            currency=currency,
            total_checked=len(records),
            reconciled_count=ok_cnt,
            exception_count=len(records) - ok_cnt,
            total_internal_net=tot_int,
            total_gateway_net=tot_gw,
            total_bank_settled=tot_bnk,
            net_unexplained_bank_variance=quantize_amount(tot_bnk - tot_int, currency),
            generated_at=now or datetime.now(UTC),
            findings=findings,
        )
