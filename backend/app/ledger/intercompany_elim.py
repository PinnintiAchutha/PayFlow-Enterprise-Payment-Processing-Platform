"""Multi-entity intercompany due-to/due-from reconciliation and consolidation elimination."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from app.core.constants import Currency
from app.core.exceptions import ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


@dataclass(frozen=True, slots=True)
class IntercompanyBooking:
    """Single entity-level intercompany receivable or payable posting."""

    booking_id: str
    legal_entity: str
    counterparty_entity: str
    direction: str  # "due_from" (asset) | "due_to" (liability)
    amount: Decimal
    currency: Currency
    reference_key: str


@dataclass(frozen=True, slots=True)
class EliminationJournalLine:
    """Balanced consolidated elimination adjustment line."""

    elimination_reference: str
    debtor_entity: str
    creditor_entity: str
    eliminated_amount: Decimal
    currency: Currency
    reference_key: str


@dataclass(frozen=True, slots=True)
class IntercompanyBreakItem:
    """Unmatched or asymmetric balance preventing clean intercompany elimination."""

    reference_key: str
    entity_a: str
    entity_b: str
    due_from_amount: Decimal
    due_to_amount: Decimal
    variance_amount: Decimal
    reason: str


@dataclass(frozen=True, slots=True)
class IntercompanyConsolidationReport:
    """Outcome of consolidated intercompany due-to/due-from elimination pass."""

    consolidation_reference: str
    currency: Currency
    generated_at: datetime
    matched_pairs_count: int
    total_eliminated_volume: Decimal
    eliminations: list[EliminationJournalLine] = field(default_factory=list)
    breaks: list[IntercompanyBreakItem] = field(default_factory=list)
    clean_consolidation: bool = True


class IntercompanyEliminationEngine:
    """Reconciles reciprocal entity postings and produces balanced elimination journals."""

    @staticmethod
    def reconcile_and_eliminate(
        bookings: list[IntercompanyBooking],
        *,
        currency: Currency = Currency.USD,
        tolerance: Decimal | str = Decimal("0.01"),
        now: datetime | None = None,
    ) -> IntercompanyConsolidationReport:
        """Group intercompany entries by reference_key & counterparty pair and eliminate parity."""
        tol = quantize_amount(tolerance, currency)
        if tol < Decimal("0"):
            raise ValidationError("Intercompany tolerance cannot be negative.")

        same_curr = [b for b in bookings if b.currency == currency]
        grouped: dict[tuple[str, str, str], dict[str, Decimal]] = {}

        for b in same_curr:
            if b.legal_entity == b.counterparty_entity:
                raise ValidationError(
                    f"Booking '{b.booking_id}' cannot have identical entity and counterparty."
                )
            amt = validate_positive_amount(b.amount, currency=currency)
            if b.direction == "due_from":
                pair = (b.reference_key, b.legal_entity, b.counterparty_entity)
            elif b.direction == "due_to":
                pair = (b.reference_key, b.counterparty_entity, b.legal_entity)
            else:
                raise ValidationError(f"Unsupported intercompany direction '{b.direction}'.")

            bucket = grouped.setdefault(
                pair, {"due_from": Decimal("0"), "due_to": Decimal("0")}
            )
            bucket[b.direction] = quantize_amount(bucket[b.direction] + amt, currency)

        eliminations: list[EliminationJournalLine] = []
        breaks: list[IntercompanyBreakItem] = []
        total_eliminated = Decimal("0")

        for (ref_key, creditor, debtor), sums in sorted(grouped.items()):
            df_amt = sums["due_from"]
            dt_amt = sums["due_to"]
            variance = quantize_amount(abs(df_amt - dt_amt), currency)

            if variance <= tol and min(df_amt, dt_amt) > Decimal("0"):
                elim_amt = min(df_amt, dt_amt)
                total_eliminated = quantize_amount(total_eliminated + elim_amt, currency)
                eliminations.append(
                    EliminationJournalLine(
                        elimination_reference=generate_reference("icm"),
                        debtor_entity=debtor,
                        creditor_entity=creditor,
                        eliminated_amount=elim_amt,
                        currency=currency,
                        reference_key=ref_key,
                    )
                )
            else:
                reason = (
                    "missing_counterparty_entry"
                    if (df_amt == Decimal("0") or dt_amt == Decimal("0"))
                    else "asymmetric_intercompany_amount"
                )
                breaks.append(
                    IntercompanyBreakItem(
                        reference_key=ref_key,
                        entity_a=creditor,
                        entity_b=debtor,
                        due_from_amount=df_amt,
                        due_to_amount=dt_amt,
                        variance_amount=variance,
                        reason=reason,
                    )
                )

        return IntercompanyConsolidationReport(
            consolidation_reference=generate_reference("cns"),
            currency=currency,
            generated_at=now or datetime.now(UTC),
            matched_pairs_count=len(eliminations),
            total_eliminated_volume=total_eliminated,
            eliminations=eliminations,
            breaks=breaks,
            clean_consolidation=(len(breaks) == 0),
        )
