"""Pre-arbitration and network arbitration chargeback escalation workflow engine."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.constants import Currency
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount
from app.fraud.disputes import DisputeCase, DisputeStatus


class ArbitrationStage(StrEnum):
    """Escalated network arbitration lifecycle stages following representment loss."""

    PRE_ARBITRATION_OPEN = "pre_arbitration_open"
    MERCHANT_ACCEPTED = "merchant_accepted"
    ESCALATED_TO_NETWORK = "escalated_to_network"
    NETWORK_RULED_MERCHANT_WIN = "network_ruled_merchant_win"
    NETWORK_RULED_ISSUER_WIN = "network_ruled_issuer_win"


@dataclass
class ArbitrationCase:
    """Tracks post-representment pre-arbitration and card network arbitration rulings."""

    arbitration_reference: str
    dispute_reference: str
    merchant_id: str
    currency: Currency
    principal_amount: Decimal
    network_filing_fee: Decimal
    stage: ArbitrationStage
    filing_deadline: datetime
    statements: list[str] = field(default_factory=list)
    ruling_notes: str | None = None
    fee_charged_to_merchant: Decimal = Decimal("0.00")
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    closed_at: datetime | None = None


class ArbitrationWorkflowEngine:
    """Orchestrates pre-arbitration review, $500 simulated network fee escrow & rulings."""

    STANDARD_FILING_FEE = Decimal("500.00")

    def __init__(self, *, pre_arb_window_days: int = 10) -> None:
        self.pre_arb_window_days = max(1, pre_arb_window_days)
        self._cases: dict[str, ArbitrationCase] = {}
        self._by_dispute: dict[str, str] = {}

    def initiate_pre_arbitration(
        self,
        dispute: DisputeCase,
        *,
        challenger_statement: str,
        now: datetime | None = None,
    ) -> ArbitrationCase:
        """Open pre-arbitration only after a resolved representment dispute."""
        if dispute.dispute_reference in self._by_dispute:
            raise ConflictError("Arbitration case already initiated for this dispute.")
        if dispute.status != DisputeStatus.LOST:
            raise ConflictError(
                "Pre-arbitration can only be initiated when representment ended LOST."
            )
        if len(challenger_statement.strip()) < 5:
            raise ValidationError("Challenger statement must be at least 5 characters.")

        ts = now or datetime.now(UTC)
        amt = validate_positive_amount(dispute.disputed_amount, dispute.currency)
        fee = quantize_amount(self.STANDARD_FILING_FEE, dispute.currency)
        case = ArbitrationCase(
            arbitration_reference=generate_reference("arb"),
            dispute_reference=dispute.dispute_reference,
            merchant_id=dispute.merchant_id,
            currency=dispute.currency,
            principal_amount=amt,
            network_filing_fee=fee,
            stage=ArbitrationStage.PRE_ARBITRATION_OPEN,
            filing_deadline=ts + timedelta(days=self.pre_arb_window_days),
            statements=[challenger_statement.strip()],
            fee_charged_to_merchant=quantize_amount(Decimal("0"), dispute.currency),
            created_at=ts,
        )
        self._cases[case.arbitration_reference] = case
        self._by_dispute[dispute.dispute_reference] = case.arbitration_reference
        return case

    def get_case(self, arbitration_reference: str) -> ArbitrationCase:
        """Fetch arbitration case by reference or raise NotFoundError."""
        case = self._cases.get(arbitration_reference)
        if case is None:
            raise NotFoundError(
                "ArbitrationCase not found.",
                details={"arbitration_reference": arbitration_reference},
            )
        return case

    def accept_liability(
        self,
        arbitration_reference: str,
        *,
        notes: str,
        now: datetime | None = None,
    ) -> ArbitrationCase:
        """Merchant concedes at pre-arbitration avoiding the $500 network filing fee."""
        case = self.get_case(arbitration_reference)
        if case.stage != ArbitrationStage.PRE_ARBITRATION_OPEN:
            raise ConflictError("Can only accept liability while PRE_ARBITRATION_OPEN.")
        if not notes.strip():
            raise ValidationError("Acceptance notes cannot be blank.")
        ts = now or datetime.now(UTC)
        case.stage = ArbitrationStage.MERCHANT_ACCEPTED
        case.ruling_notes = notes.strip()
        case.fee_charged_to_merchant = quantize_amount(Decimal("0"), case.currency)
        case.closed_at = ts
        return case

    def escalate_to_network(
        self,
        arbitration_reference: str,
        *,
        supplemental_brief: str,
        now: datetime | None = None,
    ) -> ArbitrationCase:
        """Submit formal card network arbitration filing before expiry deadline."""
        case = self.get_case(arbitration_reference)
        if case.stage != ArbitrationStage.PRE_ARBITRATION_OPEN:
            raise ConflictError("Case must be PRE_ARBITRATION_OPEN to escalate.")
        ts = now or datetime.now(UTC)
        if ts > case.filing_deadline:
            raise ConflictError("Pre-arbitration filing deadline has elapsed.")
        if len(supplemental_brief.strip()) < 5:
            raise ValidationError("Supplemental brief must be at least 5 characters.")
        case.statements.append(supplemental_brief.strip())
        case.stage = ArbitrationStage.ESCALATED_TO_NETWORK
        return case

    def record_network_ruling(
        self,
        arbitration_reference: str,
        *,
        merchant_prevailed: bool,
        ruling_notes: str,
        now: datetime | None = None,
    ) -> ArbitrationCase:
        """Record final binding card-network arbitration ruling & fee assessment."""
        case = self.get_case(arbitration_reference)
        if case.stage != ArbitrationStage.ESCALATED_TO_NETWORK:
            raise ConflictError("Network ruling requires ESCALATED_TO_NETWORK stage.")
        if not ruling_notes.strip():
            raise ValidationError("ruling_notes are required.")
        ts = now or datetime.now(UTC)
        if merchant_prevailed:
            case.stage = ArbitrationStage.NETWORK_RULED_MERCHANT_WIN
            case.fee_charged_to_merchant = quantize_amount(Decimal("0"), case.currency)
        else:
            case.stage = ArbitrationStage.NETWORK_RULED_ISSUER_WIN
            case.fee_charged_to_merchant = case.network_filing_fee
        case.ruling_notes = ruling_notes.strip()
        case.closed_at = ts
        return case
