"""Merchant settlement scheduling, payout simulation, retries, and cancellation service."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    Currency,
    MerchantStatus,
    SettlementStatus,
    TransactionType,
)
from app.core.exceptions import (
    ComplianceViolationError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount
from app.models.finance_compliance import Settlement, SettlementItem
from app.models.payments_wallets import Transaction
from app.notifications.service import NotificationService
from app.repositories.settlements import SettlementItemRepository, SettlementRepository
from app.repositories.users_merchants import MerchantRepository
from app.schemas.settlements import (
    SettlementDetailResponse,
    SettlementExecuteRequest,
    SettlementFilter,
    SettlementScheduleRequest,
    SettlementSummaryResponse,
)
from app.services.base import BaseService
from app.services.ledger_service import LedgerService

MAX_SETTLEMENT_RETRIES = 5


class SettlementService(BaseService):
    """Coordinates merchant settlement batch creation, payout simulation, and ledger clearing."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.settlements = SettlementRepository(session)
        self.items = SettlementItemRepository(session)
        self.merchants = MerchantRepository(session)

    def schedule_settlement(
        self,
        payload: SettlementScheduleRequest,
        *,
        commit: bool = True,
    ) -> SettlementDetailResponse:
        """Batch all eligible unsettled transactions for a verified merchant."""
        merchant = self.merchants.get_or_404(payload.merchant_id, resource_name="Merchant")
        if merchant.status != MerchantStatus.VERIFIED.value:
            raise ComplianceViolationError(
                "Settlements can only be scheduled for verified merchants.",
                details={"merchant_id": merchant.id, "merchant_status": merchant.status},
            )

        eligible = self.settlements.list_unsettled_eligible_transactions(
            merchant_id=merchant.id,
            currency=payload.currency.value,
            cutoff_at=payload.cutoff_at,
        )
        if not eligible:
            raise ValidationError(
                "No eligible unsettled transactions available for settlement.",
                details={"merchant_id": merchant.id, "currency": payload.currency.value},
            )

        gross_amount = Decimal("0.0000")
        fee_amount = Decimal("0.0000")
        refund_deductions = Decimal("0.0000")

        for tx in eligible:
            if tx.transaction_type == TransactionType.PAYMENT.value:
                gross_amount += tx.amount
                fee_amount += tx.fee_amount
            elif tx.transaction_type == TransactionType.REFUND.value:
                refund_deductions += tx.amount

        net_payout = quantize_amount(
            gross_amount - fee_amount - refund_deductions,
            payload.currency,
        )
        if net_payout <= Decimal("0"):
            raise ValidationError(
                "Net settlement payout after fees and refunds must be greater than zero.",
                details={
                    "gross_amount": str(gross_amount),
                    "fee_amount": str(fee_amount),
                    "refund_deductions": str(refund_deductions),
                    "net_payout_amount": str(net_payout),
                },
            )

        settlement = Settlement(
            settlement_reference=generate_reference("stl"),
            merchant_id=merchant.id,
            currency=payload.currency.value,
            gross_amount=quantize_amount(gross_amount, payload.currency),
            fee_amount=quantize_amount(fee_amount, payload.currency),
            refund_deductions=quantize_amount(refund_deductions, payload.currency),
            net_payout_amount=net_payout,
            status=SettlementStatus.SCHEDULED.value,
            scheduled_for=payload.scheduled_for or datetime.now(UTC),
        )
        self.settlements.create(settlement)

        for tx in eligible:
            item = SettlementItem(
                settlement_id=settlement.id,
                transaction_id=tx.id,
                amount=tx.amount,
                fee_amount=tx.fee_amount,
                net_amount=tx.net_amount,
            )
            self.items.create(item, flush=False)
            tx.settled = True
            self.session.add(tx)

        self.session.flush()
        if commit:
            self.session.commit()
        refreshed = self.settlements.get_with_items(settlement.id)
        return SettlementDetailResponse.model_validate(refreshed)

    def execute_settlement(
        self,
        settlement_id: str,
        payload: SettlementExecuteRequest | None = None,
        *,
        commit: bool = True,
    ) -> SettlementDetailResponse:
        """Execute simulated merchant payout and record balanced settlement ledger entries."""
        settlement = self.settlements.get_with_items(settlement_id)
        if settlement is None:
            raise NotFoundError("Settlement not found.", details={"id": settlement_id})

        if settlement.status not in {
            SettlementStatus.SCHEDULED.value,
            SettlementStatus.RETRYING.value,
        }:
            raise ConflictError(
                f"Cannot execute settlement in status '{settlement.status}'.",
                details={"settlement_id": settlement.id, "status": settlement.status},
            )

        merchant = self.merchants.get_or_404(settlement.merchant_id, resource_name="Merchant")
        settlement.status = SettlementStatus.PROCESSING.value
        self.settlements.save(settlement)

        req = payload or SettlementExecuteRequest()
        simulated_fail = req.simulate_outcome == "fail" or (
            merchant.simulated_payout_account is not None
            and merchant.simulated_payout_account.upper().startswith("FAIL")
            and req.simulate_outcome != "success"
        )

        if simulated_fail:
            settlement.status = SettlementStatus.FAILED.value
            settlement.retry_count += 1
            settlement.failure_reason = (
                req.failure_reason or "Simulated bank payout rail rejected transfer."
            )
            self.settlements.save(settlement)
        else:
            settlement.status = SettlementStatus.SETTLED.value
            settlement.settled_at = datetime.now(UTC)
            settlement.payout_reference = generate_reference("payo")
            settlement.failure_reason = None
            self.settlements.save(settlement)
            LedgerService(self.session).record_settlement_payout_journal(
                settlement_reference=settlement.settlement_reference,
                payout_amount=settlement.net_payout_amount,
                currency=Currency(settlement.currency),
                commit=False,
            )

        NotificationService(self.session).notify_settlement_status(
            merchant_owner_user_id=merchant.owner_user_id,
            merchant_id=merchant.id,
            settlement_reference=settlement.settlement_reference,
            net_payout_amount=settlement.net_payout_amount,
            currency=settlement.currency,
            status=settlement.status,
            failure_reason=settlement.failure_reason,
        )

        if commit:
            self.session.commit()
        refreshed = self.settlements.get_with_items(settlement.id)
        return SettlementDetailResponse.model_validate(refreshed)

    def retry_settlement(
        self,
        settlement_id: str,
        payload: SettlementExecuteRequest | None = None,
        *,
        commit: bool = True,
    ) -> SettlementDetailResponse:
        """Retry payout for a failed settlement batch within retry limits."""
        settlement = self.settlements.get_with_items(settlement_id)
        if settlement is None:
            raise NotFoundError("Settlement not found.", details={"id": settlement_id})

        if settlement.status != SettlementStatus.FAILED.value:
            raise ConflictError(
                "Only failed settlements can be retried.",
                details={"settlement_id": settlement.id, "status": settlement.status},
            )
        if settlement.retry_count >= MAX_SETTLEMENT_RETRIES:
            raise ConflictError(
                "Maximum settlement retry attempts reached.",
                details={
                    "retry_count": settlement.retry_count,
                    "max_retries": MAX_SETTLEMENT_RETRIES,
                },
            )

        settlement.status = SettlementStatus.RETRYING.value
        self.settlements.save(settlement)
        return self.execute_settlement(settlement.id, payload=payload, commit=commit)

    def cancel_settlement(
        self,
        settlement_id: str,
        *,
        reason: str,
        commit: bool = True,
    ) -> SettlementDetailResponse:
        """Cancel a scheduled or failed batch and release included transactions."""
        settlement = self.settlements.get_with_items(settlement_id)
        if settlement is None:
            raise NotFoundError("Settlement not found.", details={"id": settlement_id})

        if settlement.status not in {
            SettlementStatus.SCHEDULED.value,
            SettlementStatus.FAILED.value,
        }:
            raise ConflictError(
                f"Cannot cancel settlement in status '{settlement.status}'.",
                details={"settlement_id": settlement.id, "status": settlement.status},
            )

        tx_ids = [item.transaction_id for item in settlement.items]
        if tx_ids:
            txs = list(
                self.session.execute(
                    select(Transaction).where(Transaction.id.in_(tx_ids))
                ).scalars().all()
            )
            for tx in txs:
                tx.settled = False
                self.session.add(tx)

        for item in list(settlement.items):
            self.session.delete(item)
        settlement.items.clear()

        settlement.status = SettlementStatus.CANCELLED.value
        settlement.failure_reason = reason
        self.settlements.save(settlement)

        if commit:
            self.session.commit()
        refreshed = self.settlements.get_with_items(settlement.id)
        return SettlementDetailResponse.model_validate(refreshed)

    def get_settlement(
        self,
        settlement_id: str,
        *,
        merchant_scope_id: str | None = None,
    ) -> SettlementDetailResponse:
        """Fetch a single settlement batch including items with optional merchant scope."""
        settlement = self.settlements.get_with_items(settlement_id)
        if settlement is None or (
            merchant_scope_id is not None and settlement.merchant_id != merchant_scope_id
        ):
            raise NotFoundError("Settlement not found.", details={"id": settlement_id})
        return SettlementDetailResponse.model_validate(settlement)

    def list_settlements(
        self,
        *,
        offset: int,
        limit: int,
        filters: SettlementFilter | None = None,
    ) -> tuple[list[Settlement], int]:
        """List paginated settlements matching optional filters."""
        flt = filters or SettlementFilter()
        return self.settlements.list_settlements(
            offset=offset,
            limit=limit,
            merchant_id=flt.merchant_id,
            status=flt.status,
            currency=flt.currency.value if flt.currency else None,
        )

    def get_summary(self, *, merchant_id: str | None = None) -> SettlementSummaryResponse:
        """Return aggregate settlement counts and settled volume totals."""
        stats = self.settlements.summarize_settlements(merchant_id=merchant_id)
        counts: dict[str, int] = stats["status_counts"]  # type: ignore[assignment]
        return SettlementSummaryResponse(
            total_batches=int(stats["total_batches"]),  # type: ignore[arg-type]
            scheduled_batches=counts.get(SettlementStatus.SCHEDULED.value, 0),
            processing_batches=counts.get(SettlementStatus.PROCESSING.value, 0),
            settled_batches=counts.get(SettlementStatus.SETTLED.value, 0),
            failed_batches=counts.get(SettlementStatus.FAILED.value, 0),
            retrying_batches=counts.get(SettlementStatus.RETRYING.value, 0),
            cancelled_batches=counts.get(SettlementStatus.CANCELLED.value, 0),
            total_gross_settled=quantize_amount(stats["total_gross_settled"]),  # type: ignore[arg-type]
            total_fees_settled=quantize_amount(stats["total_fees_settled"]),  # type: ignore[arg-type]
            total_refund_deductions=quantize_amount(stats["total_refund_deductions"]),  # type: ignore[arg-type]
            total_net_payouts=quantize_amount(stats["total_net_payouts"]),  # type: ignore[arg-type]
        )
