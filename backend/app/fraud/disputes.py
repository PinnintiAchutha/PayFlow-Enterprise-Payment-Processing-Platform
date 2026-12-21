"""Simulated chargeback dispute lifecycle, representment evidence, and ratio monitoring."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, LimitExceededError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount


class DisputeReasonCode(StrEnum):
    """Standardized simulated dispute/chargeback reason classifications."""

    FRAUDULENT_ACTIVITY = "fraudulent_activity"
    PRODUCT_NOT_RECEIVED = "product_not_received"
    NOT_AS_DESCRIBED = "not_as_described"
    DUPLICATE_PROCESSING = "duplicate_processing"
    SUBSCRIPTION_CANCELLED = "subscription_cancelled"


class DisputeStatus(StrEnum):
    """Chargeback representment lifecycle states."""

    OPENED = "opened"
    NEEDS_RESPONSE = "needs_response"
    EVIDENCE_SUBMITTED = "evidence_submitted"
    UNDER_REVIEW = "under_review"
    WON = "won"
    LOST = "lost"
    EXPIRED = "expired"


@dataclass(frozen=True, slots=True)
class DisputeEvidenceItem:
    """Supporting representment artifact attached by a merchant."""

    evidence_reference: str
    evidence_type: str  # delivery_proof, invoice, avs_match, customer_communication
    summary: str
    submitted_by: str
    submitted_at: datetime


@dataclass
class DisputeCase:
    """Represents a simulated payment dispute and merchant liability exposure."""

    dispute_reference: str
    payment_reference: str
    merchant_id: str
    customer_user_id: str
    currency: Currency
    disputed_amount: Decimal
    dispute_fee: Decimal
    reason_code: DisputeReasonCode
    status: DisputeStatus
    opened_at: datetime
    due_at: datetime
    resolved_at: datetime | None = None
    resolution_notes: str | None = None
    evidence_items: list[DisputeEvidenceItem] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class MerchantDisputeRatioSummary:
    """Compliance monitoring summary comparing merchant disputes to total captured count."""

    merchant_id: str
    total_captured_payments: int
    total_disputes: int
    won_disputes: int
    lost_disputes: int
    open_disputes: int
    dispute_rate_percent: Decimal
    monitoring_threshold_exceeded: bool
    total_lost_principal: Decimal
    total_dispute_fees_charged: Decimal


_VALID_DISPUTE_TRANSITIONS: dict[DisputeStatus, frozenset[DisputeStatus]] = {
    DisputeStatus.OPENED: frozenset({DisputeStatus.NEEDS_RESPONSE, DisputeStatus.UNDER_REVIEW}),
    DisputeStatus.NEEDS_RESPONSE: frozenset(
        {DisputeStatus.EVIDENCE_SUBMITTED, DisputeStatus.LOST, DisputeStatus.EXPIRED}
    ),
    DisputeStatus.EVIDENCE_SUBMITTED: frozenset({DisputeStatus.UNDER_REVIEW}),
    DisputeStatus.UNDER_REVIEW: frozenset({DisputeStatus.WON, DisputeStatus.LOST}),
    DisputeStatus.WON: frozenset(),
    DisputeStatus.LOST: frozenset(),
    DisputeStatus.EXPIRED: frozenset(),
}


class DisputeCaseManager:
    """Manages dispute opening, representment deadlines, evidence, outcomes, and ratio alerts."""

    DEFAULT_DISPUTE_FEE = Decimal("15.00")
    THRESHOLD_DISPUTE_PERCENT = Decimal("1.00")

    def __init__(self, *, response_window_days: int = 14) -> None:
        self.response_window_days = response_window_days
        self._cases: dict[str, DisputeCase] = {}
        self._disputed_by_payment: dict[str, Decimal] = {}

    def open_dispute(
        self,
        *,
        payment_reference: str,
        merchant_id: str,
        customer_user_id: str,
        captured_amount: Decimal,
        disputed_amount: Decimal,
        currency: Currency,
        reason_code: DisputeReasonCode,
        now: datetime | None = None,
    ) -> DisputeCase:
        """Open a dispute against a captured payment validating cumulative liability cap."""
        amt = validate_positive_amount(disputed_amount, currency)
        max_cap = quantize_amount(captured_amount, currency)
        already_disputed = self._disputed_by_payment.get(payment_reference, Decimal("0"))
        if already_disputed + amt > max_cap:
            raise LimitExceededError(
                "Disputed amount exceeds remaining disputable balance on payment.",
                details={
                    "payment_reference": payment_reference,
                    "remaining": str(max_cap - already_disputed),
                    "requested": str(amt),
                },
            )

        ts = now or datetime.now(UTC)
        fee = quantize_amount(self.DEFAULT_DISPUTE_FEE, currency)
        case = DisputeCase(
            dispute_reference=generate_reference("dsp"),
            payment_reference=payment_reference,
            merchant_id=merchant_id,
            customer_user_id=customer_user_id,
            currency=currency,
            disputed_amount=amt,
            dispute_fee=fee,
            reason_code=reason_code,
            status=DisputeStatus.NEEDS_RESPONSE,
            opened_at=ts,
            due_at=ts + timedelta(days=self.response_window_days),
        )
        self._cases[case.dispute_reference] = case
        self._disputed_by_payment[payment_reference] = already_disputed + amt
        return case

    def submit_evidence(
        self,
        *,
        dispute_reference: str,
        evidence_type: str,
        summary: str,
        submitted_by: str,
        now: datetime | None = None,
    ) -> DisputeCase:
        """Attach representment evidence if within deadline and eligible state."""
        case = self._get_case(dispute_reference)
        ts = now or datetime.now(UTC)
        if ts > case.due_at:
            case.status = DisputeStatus.EXPIRED
            raise ConflictError(
                "Dispute representment deadline has expired.",
                details={"dispute_reference": dispute_reference, "due_at": case.due_at.isoformat()},
            )

        if case.status not in {
            DisputeStatus.NEEDS_RESPONSE,
            DisputeStatus.EVIDENCE_SUBMITTED,
        }:
            raise ConflictError(
                f"Cannot submit evidence while dispute is '{case.status.value}'."
            )
        if not summary.strip():
            raise ValidationError("Evidence summary description cannot be blank.")

        case.evidence_items.append(
            DisputeEvidenceItem(
                evidence_reference=generate_reference("evd"),
                evidence_type=evidence_type,
                summary=summary.strip(),
                submitted_by=submitted_by,
                submitted_at=ts,
            )
        )
        case.status = DisputeStatus.EVIDENCE_SUBMITTED
        return case

    def resolve_dispute(
        self,
        *,
        dispute_reference: str,
        outcome: DisputeStatus,
        notes: str,
        now: datetime | None = None,
    ) -> DisputeCase:
        """Adjudicate a dispute to WON or LOST."""
        case = self._get_case(dispute_reference)
        if outcome not in {DisputeStatus.WON, DisputeStatus.LOST}:
            raise ValidationError("Dispute resolution outcome must be 'won' or 'lost'.")
        if not notes.strip():
            raise ValidationError("Resolution notes are required when adjudicating a dispute.")

        if case.status == DisputeStatus.EVIDENCE_SUBMITTED:
            case.status = DisputeStatus.UNDER_REVIEW

        allowed = _VALID_DISPUTE_TRANSITIONS.get(case.status, frozenset())
        if outcome not in allowed:
            raise ConflictError(
                f"Cannot resolve dispute from '{case.status.value}' to '{outcome.value}'."
            )

        case.status = outcome
        case.resolution_notes = notes.strip()
        case.resolved_at = now or datetime.now(UTC)
        if outcome == DisputeStatus.WON:
            case.dispute_fee = quantize_amount(Decimal("0"), case.currency)
        return case

    def compute_merchant_ratio(
        self,
        *,
        merchant_id: str,
        total_captured_payments: int,
    ) -> MerchantDisputeRatioSummary:
        """Compute dispute rate vs threshold monitoring status for a merchant."""
        cases = [c for c in self._cases.values() if c.merchant_id == merchant_id]
        won = sum(1 for c in cases if c.status == DisputeStatus.WON)
        lost = sum(1 for c in cases if c.status in {DisputeStatus.LOST, DisputeStatus.EXPIRED})
        open_cnt = sum(
            1
            for c in cases
            if c.status
            in {
                DisputeStatus.OPENED,
                DisputeStatus.NEEDS_RESPONSE,
                DisputeStatus.EVIDENCE_SUBMITTED,
                DisputeStatus.UNDER_REVIEW,
            }
        )
        rate = (
            quantize_amount(
                (Decimal(len(cases)) / Decimal(total_captured_payments)) * Decimal("100")
            )
            if total_captured_payments > 0
            else Decimal("0.00")
        )
        lost_statuses = {DisputeStatus.LOST, DisputeStatus.EXPIRED}
        lost_principal = sum(
            (c.disputed_amount for c in cases if c.status in lost_statuses),
            start=Decimal("0.00"),
        )
        fees = sum(
            (c.dispute_fee for c in cases if c.status != DisputeStatus.WON),
            start=Decimal("0.00"),
        )
        return MerchantDisputeRatioSummary(
            merchant_id=merchant_id,
            total_captured_payments=total_captured_payments,
            total_disputes=len(cases),
            won_disputes=won,
            lost_disputes=lost,
            open_disputes=open_cnt,
            dispute_rate_percent=rate,
            monitoring_threshold_exceeded=rate > self.THRESHOLD_DISPUTE_PERCENT,
            total_lost_principal=quantize_amount(lost_principal),
            total_dispute_fees_charged=quantize_amount(fees),
        )

    def _get_case(self, dispute_reference: str) -> DisputeCase:
        case = self._cases.get(dispute_reference)
        if case is None:
            raise NotFoundError(
                "DisputeCase not found.",
                details={"dispute_reference": dispute_reference},
            )
        return case
