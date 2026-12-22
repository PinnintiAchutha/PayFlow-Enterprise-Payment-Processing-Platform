"""Transaction management, search, status transitions, and summary aggregation service."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import TransactionStatus, UserRole
from app.core.exceptions import AuthorizationError, ConflictError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount
from app.models.payments_wallets import Transaction
from app.repositories.payments import TransactionRepository
from app.repositories.users_merchants import MerchantRepository
from app.schemas.transactions import (
    TransactionCreateRequest,
    TransactionResponse,
    TransactionStatusUpdateRequest,
    TransactionSummaryResponse,
)
from app.services.base import BaseService

_PRIVILEGED_TX_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.RISK_ANALYST.value,
        UserRole.AUDITOR.value,
    }
)

_ALLOWED_TX_TRANSITIONS: dict[TransactionStatus, frozenset[TransactionStatus]] = {
    TransactionStatus.PENDING: frozenset(
        {
            TransactionStatus.PROCESSING,
            TransactionStatus.COMPLETED,
            TransactionStatus.FAILED,
            TransactionStatus.CANCELLED,
        }
    ),
    TransactionStatus.PROCESSING: frozenset(
        {TransactionStatus.COMPLETED, TransactionStatus.FAILED}
    ),
    TransactionStatus.COMPLETED: frozenset({TransactionStatus.REVERSED}),
    TransactionStatus.FAILED: frozenset(),
    TransactionStatus.REVERSED: frozenset(),
    TransactionStatus.CANCELLED: frozenset(),
}


class TransactionService(BaseService):
    """Coordinates transaction queries, creation, status updates, and aggregations."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.transactions = TransactionRepository(session)
        self.merchants = MerchantRepository(session)

    def create_transaction(self, payload: TransactionCreateRequest) -> TransactionResponse:
        """Create an administrative or operational transaction record."""
        amount = quantize_amount(payload.amount, payload.currency)
        fee = quantize_amount(payload.fee_amount, payload.currency)
        if fee > amount:
            raise ValidationError("Fee amount cannot exceed transaction amount.")
        net = quantize_amount(amount - fee, payload.currency)

        tx = Transaction(
            transaction_reference=generate_reference("txn"),
            merchant_id=payload.merchant_id,
            customer_user_id=payload.customer_user_id,
            transaction_type=payload.transaction_type.value,
            status=TransactionStatus.COMPLETED.value,
            amount=amount,
            fee_amount=fee,
            net_amount=net,
            currency=payload.currency.value,
            notes=payload.notes,
        )
        self.transactions.create(tx)
        self.session.commit()
        return TransactionResponse.model_validate(tx)

    def _scope_merchant_for_actor(
        self, merchant_id: str | None, actor_id: str, actor_roles: frozenset[str]
    ) -> tuple[str | None, str | None, bool]:
        """Determine allowed (merchant_id, customer_user_id, empty_result) scope."""
        if actor_roles & _PRIVILEGED_TX_ROLES:
            return merchant_id, None, False
        if UserRole.MERCHANT.value in actor_roles:
            owned = {m.id for m in self.merchants.list_by_owner(actor_id)}
            if not owned:
                return None, None, True
            if merchant_id:
                if merchant_id not in owned:
                    return None, None, True
                return merchant_id, None, False
            return next(iter(owned)), None, False
        return merchant_id, actor_id, False

    def search_transactions(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
        transaction_type: str | None = None,
        status: str | None = None,
        currency: str | None = None,
        reconciliation_status: str | None = None,
        settled: bool | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        query: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[TransactionResponse], int]:
        """Search transactions scoped by caller role."""
        scoped_merchant, scoped_customer, is_empty = self._scope_merchant_for_actor(
            merchant_id, actor_id, actor_roles
        )
        if is_empty:
            return [], 0
        rows, total = self.transactions.search_transactions(
            merchant_id=scoped_merchant,
            customer_user_id=scoped_customer,
            transaction_type=transaction_type,
            status=status,
            currency=currency,
            reconciliation_status=reconciliation_status,
            settled=settled,
            date_from=date_from,
            date_to=date_to,
            query=query,
            offset=offset,
            limit=limit,
        )
        return [TransactionResponse.model_validate(row) for row in rows], total

    def get_transaction(
        self, transaction_id: str, *, actor_id: str, actor_roles: frozenset[str]
    ) -> TransactionResponse:
        """Retrieve a transaction with role-based ownership validation."""
        tx = self.transactions.get_or_404(transaction_id, resource_name="Transaction")
        if actor_roles & _PRIVILEGED_TX_ROLES:
            return TransactionResponse.model_validate(tx)
        if tx.customer_user_id == actor_id:
            return TransactionResponse.model_validate(tx)
        if tx.merchant_id:
            merchant = self.merchants.get_by_id(tx.merchant_id)
            if merchant is not None and merchant.owner_user_id == actor_id:
                return TransactionResponse.model_validate(tx)
        raise AuthorizationError("You do not have permission to view this transaction.")

    def update_transaction_status(
        self, transaction_id: str, payload: TransactionStatusUpdateRequest
    ) -> TransactionResponse:
        """Update transaction processing status and/or reconciliation status."""
        tx = self.transactions.get_or_404(transaction_id, resource_name="Transaction")
        if payload.status is not None and payload.status.value != tx.status:
            curr = TransactionStatus(tx.status)
            allowed = _ALLOWED_TX_TRANSITIONS.get(curr, frozenset())
            if payload.status not in allowed:
                raise ConflictError(
                    f"Cannot transition transaction from '{curr.value}' "
                    f"to '{payload.status.value}'."
                )
            tx.status = payload.status.value
        if payload.reconciliation_status is not None:
            tx.reconciliation_status = payload.reconciliation_status.value
        if payload.notes is not None:
            tx.notes = payload.notes
        self.transactions.save(tx)
        self.session.commit()
        return TransactionResponse.model_validate(tx)

    def summarize_transactions(
        self,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        merchant_id: str | None = None,
    ) -> TransactionSummaryResponse:
        """Compute decimal-safe totals and counts across visible transactions."""
        rows, _ = self.search_transactions(
            actor_id=actor_id,
            actor_roles=actor_roles,
            merchant_id=merchant_id,
            offset=0,
            limit=5000,
        )
        completed = [r for r in rows if r.status == TransactionStatus.COMPLETED.value]
        failed = [r for r in rows if r.status == TransactionStatus.FAILED.value]
        pending = [r for r in rows if r.status == TransactionStatus.PENDING.value]

        gross = sum((r.amount for r in completed), Decimal("0.0000"))
        fees = sum((r.fee_amount for r in completed), Decimal("0.0000"))
        net = sum((r.net_amount for r in completed), Decimal("0.0000"))
        return TransactionSummaryResponse(
            total_count=len(rows),
            completed_count=len(completed),
            failed_count=len(failed),
            pending_count=len(pending),
            total_gross_amount=gross,
            total_fee_amount=fees,
            total_net_amount=net,
        )
