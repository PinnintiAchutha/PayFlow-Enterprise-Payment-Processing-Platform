"""Pure comparison engine matching internal transactions against simulated gateway logs."""

from dataclasses import dataclass
from decimal import Decimal

from app.core.constants import Currency, ReconciliationStatus, TransactionStatus
from app.core.money import quantize_amount


@dataclass(frozen=True, slots=True)
class InternalSnapshot:
    """Normalized internal transaction entry for reconciliation."""

    transaction_id: str
    payment_reference: str
    amount: Decimal
    status: str
    currency: str = Currency.USD.value


@dataclass(frozen=True, slots=True)
class GatewaySnapshot:
    """Normalized external gateway feed entry for reconciliation."""

    payment_reference: str
    gateway_amount: Decimal
    gateway_status: str = TransactionStatus.COMPLETED.value


@dataclass(frozen=True, slots=True)
class ReconciliationMatchResult:
    """Result of comparing an internal transaction and a gateway feed entry."""

    transaction_id: str | None
    payment_reference: str
    internal_amount: Decimal | None
    gateway_amount: Decimal | None
    status: ReconciliationStatus
    discrepancy_type: str | None = None


class ReconciliationMatcher:
    """Detects exact matches and financial/status discrepancies across two ledgers."""

    def compare(
        self,
        internal_rows: list[InternalSnapshot],
        gateway_rows: list[GatewaySnapshot],
    ) -> list[ReconciliationMatchResult]:
        """Compare internal and gateway snapshots returning per-reference outcomes."""
        gateway_by_ref: dict[str, GatewaySnapshot] = {
            row.payment_reference: row for row in gateway_rows
        }
        seen_gateway_refs: set[str] = set()
        results: list[ReconciliationMatchResult] = []

        for internal in internal_rows:
            gw = gateway_by_ref.get(internal.payment_reference)
            if gw is not None:
                seen_gateway_refs.add(internal.payment_reference)
                currency_enum = Currency(internal.currency)
                norm_internal = quantize_amount(internal.amount, currency_enum)
                norm_gateway = quantize_amount(gw.gateway_amount, currency_enum)

                if norm_internal != norm_gateway:
                    results.append(
                        ReconciliationMatchResult(
                            transaction_id=internal.transaction_id,
                            payment_reference=internal.payment_reference,
                            internal_amount=norm_internal,
                            gateway_amount=norm_gateway,
                            status=ReconciliationStatus.DISCREPANCY,
                            discrepancy_type="amount_mismatch",
                        )
                    )
                elif internal.status != gw.gateway_status:
                    results.append(
                        ReconciliationMatchResult(
                            transaction_id=internal.transaction_id,
                            payment_reference=internal.payment_reference,
                            internal_amount=norm_internal,
                            gateway_amount=norm_gateway,
                            status=ReconciliationStatus.DISCREPANCY,
                            discrepancy_type="status_mismatch",
                        )
                    )
                else:
                    results.append(
                        ReconciliationMatchResult(
                            transaction_id=internal.transaction_id,
                            payment_reference=internal.payment_reference,
                            internal_amount=norm_internal,
                            gateway_amount=norm_gateway,
                            status=ReconciliationStatus.MATCHED,
                            discrepancy_type=None,
                        )
                    )
            else:
                if internal.status == TransactionStatus.FAILED.value:
                    # Failed internal attempts are not expected in gateway clearing logs.
                    continue
                results.append(
                    ReconciliationMatchResult(
                        transaction_id=internal.transaction_id,
                        payment_reference=internal.payment_reference,
                        internal_amount=internal.amount,
                        gateway_amount=None,
                        status=ReconciliationStatus.DISCREPANCY,
                        discrepancy_type="missing_in_gateway",
                    )
                )

        for ref, gw in gateway_by_ref.items():
            if ref in seen_gateway_refs:
                continue
            results.append(
                ReconciliationMatchResult(
                    transaction_id=None,
                    payment_reference=ref,
                    internal_amount=None,
                    gateway_amount=gw.gateway_amount,
                    status=ReconciliationStatus.DISCREPANCY,
                    discrepancy_type="missing_internally",
                )
            )

        return results
