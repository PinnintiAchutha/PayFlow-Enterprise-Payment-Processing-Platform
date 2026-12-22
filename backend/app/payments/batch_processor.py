"""Bulk payment batch CSV ingestion, dry-run validation, and isolated execution engine."""

import csv
import io
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency, PaymentMethod
from app.core.exceptions import PayFlowError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, to_decimal
from app.payments.service import PaymentService
from app.schemas.payments import PaymentInitiateRequest


@dataclass(frozen=True, slots=True)
class BatchRowInstruction:
    """Validated payment instruction parsed from a bulk CSV batch."""

    row_number: int
    customer_user_id: str
    merchant_id: str
    amount: Decimal
    currency: Currency
    payment_method: PaymentMethod
    description: str
    idempotency_key: str


@dataclass(frozen=True, slots=True)
class BatchRowOutcome:
    """Execution or validation outcome for a single row in a batch file."""

    row_number: int
    succeeded: bool
    payment_reference: str | None = None
    amount: Decimal | None = None
    error_message: str | None = None


@dataclass(frozen=True, slots=True)
class BatchExecutionReport:
    """Overall summary of bulk CSV payment dry-run or execution."""

    batch_reference: str
    dry_run: bool
    total_rows: int
    valid_rows: int
    succeeded_count: int
    failed_count: int
    total_accepted_amount: Decimal
    row_outcomes: list[BatchRowOutcome] = field(default_factory=list)


class BatchPaymentProcessor:
    """Validates and processes bulk simulated payment batches with row-level isolation."""

    REQUIRED_COLUMNS = frozenset({"customer_user_id", "merchant_id", "amount", "currency"})

    def __init__(self, session: Session) -> None:
        self.session = session
        self.payment_service = PaymentService(session)

    def process_csv(
        self,
        raw_csv: str,
        *,
        batch_reference: str | None = None,
        dry_run: bool = False,
        max_rows: int = 500,
    ) -> BatchExecutionReport:
        """Parse bulk CSV, validate every row, and optionally execute payments."""
        if not raw_csv or not raw_csv.strip():
            raise ValidationError("Batch payment CSV cannot be empty.")

        reader = csv.DictReader(io.StringIO(raw_csv.strip()))
        headers = {h.strip() for h in (reader.fieldnames or [])}
        missing = self.REQUIRED_COLUMNS - headers
        if missing:
            raise ValidationError(
                "Batch CSV is missing required headers.",
                details={"missing_headers": sorted(missing)},
            )

        batch_ref = batch_reference or generate_reference("bat")
        rows = list(reader)
        if len(rows) > max_rows:
            raise ValidationError(
                f"Batch exceeds maximum allowed size ({max_rows} rows).",
                details={"row_count": len(rows)},
            )

        outcomes: list[BatchRowOutcome] = []
        valid_instructions: list[BatchRowInstruction] = []
        accepted_total = Decimal("0.00")

        for idx, raw_row in enumerate(rows, start=1):
            try:
                inst = self._parse_row(idx, raw_row, batch_ref)
                valid_instructions.append(inst)
                if dry_run:
                    accepted_total += inst.amount
                    outcomes.append(
                        BatchRowOutcome(
                            row_number=idx,
                            succeeded=True,
                            amount=inst.amount,
                        )
                    )
            except (PayFlowError, ValueError) as exc:
                outcomes.append(
                    BatchRowOutcome(
                        row_number=idx,
                        succeeded=False,
                        error_message=str(exc),
                    )
                )

        if not dry_run:
            for inst in valid_instructions:
                try:
                    res, _ = self.payment_service.initiate_payment(
                        customer_user_id=inst.customer_user_id,
                        payload=PaymentInitiateRequest(
                            merchant_id=inst.merchant_id,
                            amount=inst.amount,
                            currency=inst.currency,
                            payment_method=inst.payment_method,
                            simulated_token="tok_batch_4242",
                            auto_capture=True,
                            description=inst.description,
                        ),
                        idempotency_key=inst.idempotency_key,
                        endpoint="/api/v1/payments/batch",
                    )
                    succeeded = str(res.status) in {"captured", "authorized"}
                    if succeeded:
                        accepted_total += inst.amount
                    outcomes.append(
                        BatchRowOutcome(
                            row_number=inst.row_number,
                            succeeded=succeeded,
                            payment_reference=res.payment_reference,
                            amount=inst.amount,
                            error_message=None if succeeded else res.failure_reason,
                        )
                    )
                except PayFlowError as exc:
                    outcomes.append(
                        BatchRowOutcome(
                            row_number=inst.row_number,
                            succeeded=False,
                            error_message=exc.message,
                        )
                    )

        outcomes.sort(key=lambda o: o.row_number)
        succeeded_count = sum(1 for o in outcomes if o.succeeded)
        failed_count = len(outcomes) - succeeded_count

        return BatchExecutionReport(
            batch_reference=batch_ref,
            dry_run=dry_run,
            total_rows=len(rows),
            valid_rows=len(valid_instructions),
            succeeded_count=succeeded_count,
            failed_count=failed_count,
            total_accepted_amount=quantize_amount(accepted_total),
            row_outcomes=outcomes,
        )

    @staticmethod
    def _parse_row(row_num: int, row: dict[str, str | None], batch_ref: str) -> BatchRowInstruction:
        cust_id = (row.get("customer_user_id") or "").strip()
        merch_id = (row.get("merchant_id") or "").strip()
        raw_amt = (row.get("amount") or "").strip()
        raw_curr = (row.get("currency") or "USD").strip().upper()
        raw_method = (row.get("payment_method") or PaymentMethod.SIMULATED_CARD.value).strip()
        desc = (row.get("description") or f"Batch row {row_num}").strip()

        if len(cust_id) < 10 or len(merch_id) < 10:
            raise ValidationError("Invalid customer_user_id or merchant_id.")
        currency = Currency(raw_curr)
        amount = quantize_amount(to_decimal(raw_amt), currency)
        if amount <= Decimal("0"):
            raise ValidationError("Batch row amount must be positive.")

        return BatchRowInstruction(
            row_number=row_num,
            customer_user_id=cust_id,
            merchant_id=merch_id,
            amount=amount,
            currency=currency,
            payment_method=PaymentMethod(raw_method),
            description=desc[:255],
            idempotency_key=f"{batch_ref}:row:{row_num}",
        )
