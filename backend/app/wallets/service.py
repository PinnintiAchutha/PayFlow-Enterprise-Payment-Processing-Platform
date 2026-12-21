"""Virtual wallet orchestration service with limit enforcement and double-spend protection."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency, UserRole, WalletStatus
from app.core.exceptions import (
    AuthorizationError,
    ConflictError,
    LimitExceededError,
    ValidationError,
)
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount
from app.models.payments_wallets import Wallet, WalletTransaction
from app.repositories.users_merchants import MerchantRepository
from app.repositories.wallets import WalletRepository, WalletTransactionRepository
from app.schemas.wallets import (
    WalletCreateRequest,
    WalletLimitsUpdateRequest,
    WalletOperationRequest,
    WalletResponse,
    WalletStatementResponse,
    WalletStatusUpdateRequest,
    WalletTransactionResponse,
    WalletTransferRequest,
)
from app.services.base import BaseService

_PRIVILEGED_WALLET_ROLES = frozenset(
    {
        UserRole.SUPER_ADMIN.value,
        UserRole.ADMIN.value,
        UserRole.FINANCE_OPERATOR.value,
        UserRole.AUDITOR.value,
    }
)


class WalletService(BaseService):
    """Manages virtual wallets, atomic credits/debits, transfers, limits, and statements."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.wallets = WalletRepository(session)
        self.wallet_txs = WalletTransactionRepository(session)
        self.merchants = MerchantRepository(session)

    def _assert_wallet_access(
        self, wallet: Wallet, actor_id: str, actor_roles: frozenset[str], *, write: bool = False
    ) -> None:
        admin_roles = {UserRole.SUPER_ADMIN.value, UserRole.ADMIN.value}
        if write and (actor_roles & {UserRole.AUDITOR.value}) and wallet.owner_user_id != actor_id:
            raise AuthorizationError("Auditors have read-only wallet access.")
        if wallet.owner_user_id == actor_id:
            return
        if actor_roles & (admin_roles if write else _PRIVILEGED_WALLET_ROLES):
            return
        raise AuthorizationError("You do not have permission to access this wallet.")

    def _assert_wallet_active(self, wallet: Wallet) -> None:
        if wallet.status != WalletStatus.ACTIVE.value:
            raise ConflictError(
                f"Wallet '{wallet.wallet_reference}' is '{wallet.status}' and cannot transact."
            )

    def _enforce_debit_limits(self, wallet: Wallet, debit_amount: Decimal) -> None:
        spent_24h = self.wallet_txs.sum_debits_last_24h(wallet.id)
        if spent_24h + debit_amount > wallet.daily_limit:
            raise LimitExceededError(
                "Operation exceeds wallet daily spending limit.",
                details={
                    "daily_limit": str(wallet.daily_limit),
                    "spent_last_24h": str(spent_24h),
                    "requested": str(debit_amount),
                },
            )
        spent_30d = self.wallet_txs.sum_debits_last_30d(wallet.id)
        if spent_30d + debit_amount > wallet.monthly_limit:
            raise LimitExceededError(
                "Operation exceeds wallet monthly spending limit.",
                details={
                    "monthly_limit": str(wallet.monthly_limit),
                    "spent_last_30d": str(spent_30d),
                    "requested": str(debit_amount),
                },
            )

    def create_wallet(
        self,
        *,
        owner_user_id: str,
        actor_roles: frozenset[str],
        payload: WalletCreateRequest,
    ) -> WalletResponse:
        """Create a new customer or merchant virtual wallet."""
        if payload.daily_limit > payload.monthly_limit:
            raise ValidationError("Daily limit cannot exceed monthly limit.")

        existing = self.wallets.get_by_owner_currency_type(
            owner_user_id=owner_user_id,
            currency=payload.currency.value,
            wallet_type=payload.wallet_type,
        )
        if existing is not None:
            raise ConflictError(
                f"A {payload.wallet_type} wallet in {payload.currency.value} already exists."
            )

        if payload.wallet_type == "merchant":
            if not payload.merchant_id:
                raise ValidationError("merchant_id is required when creating a merchant wallet.")
            merchant = self.merchants.get_or_404(payload.merchant_id, resource_name="Merchant")
            if merchant.owner_user_id != owner_user_id and not (
                actor_roles & {UserRole.ADMIN.value, UserRole.SUPER_ADMIN.value}
            ):
                raise AuthorizationError("Cannot create wallet for a merchant you do not own.")

        curr = payload.currency
        wallet = Wallet(
            wallet_reference=generate_reference("wal"),
            owner_user_id=owner_user_id,
            merchant_id=payload.merchant_id,
            wallet_type=payload.wallet_type,
            currency=curr.value,
            status=WalletStatus.ACTIVE.value,
            available_balance=Decimal("0.0000"),
            pending_balance=Decimal("0.0000"),
            daily_limit=quantize_amount(payload.daily_limit, curr),
            monthly_limit=quantize_amount(payload.monthly_limit, curr),
        )
        self.wallets.create(wallet)
        self.session.commit()
        return WalletResponse.model_validate(wallet)

    def credit_wallet(
        self,
        wallet_id: str,
        payload: WalletOperationRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        commit: bool = True,
    ) -> WalletTransactionResponse:
        """Atomically credit funds into an active virtual wallet."""
        wallet = self.wallets.get_or_404(wallet_id, resource_name="Wallet")
        self._assert_wallet_access(wallet, actor_id, actor_roles, write=True)
        self._assert_wallet_active(wallet)

        curr = Currency(wallet.currency)
        amount = validate_positive_amount(payload.amount, curr)
        before = wallet.available_balance
        updated = self.wallets.atomic_adjust_balance(wallet=wallet, delta=amount)

        entry = WalletTransaction(
            wallet_id=updated.id,
            reference=generate_reference("wtx"),
            operation_type="credit",
            amount=amount,
            currency=wallet.currency,
            balance_before=before,
            balance_after=updated.available_balance,
            related_reference=payload.related_reference,
            description=payload.description.strip(),
        )
        self.wallet_txs.create(entry)
        if commit:
            self.session.commit()
        return WalletTransactionResponse.model_validate(entry)

    def debit_wallet(
        self,
        wallet_id: str,
        payload: WalletOperationRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        commit: bool = True,
    ) -> WalletTransactionResponse:
        """Atomically debit funds from an active virtual wallet with limit & balance checks."""
        wallet = self.wallets.get_or_404(wallet_id, resource_name="Wallet")
        self._assert_wallet_access(wallet, actor_id, actor_roles, write=True)
        self._assert_wallet_active(wallet)

        curr = Currency(wallet.currency)
        amount = validate_positive_amount(payload.amount, curr)
        self._enforce_debit_limits(wallet, amount)

        before = wallet.available_balance
        updated = self.wallets.atomic_adjust_balance(wallet=wallet, delta=-amount)

        entry = WalletTransaction(
            wallet_id=updated.id,
            reference=generate_reference("wtx"),
            operation_type="debit",
            amount=amount,
            currency=wallet.currency,
            balance_before=before,
            balance_after=updated.available_balance,
            related_reference=payload.related_reference,
            description=payload.description.strip(),
        )
        self.wallet_txs.create(entry)
        if commit:
            self.session.commit()
        return WalletTransactionResponse.model_validate(entry)

    def transfer(
        self,
        payload: WalletTransferRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> tuple[WalletTransactionResponse, WalletTransactionResponse]:
        """Atomically transfer funds between two wallets of matching currency."""
        if payload.source_wallet_id == payload.destination_wallet_id:
            raise ValidationError("Source and destination wallets must be different.")

        src = self.wallets.get_or_404(payload.source_wallet_id, resource_name="Source Wallet")
        dst = self.wallets.get_or_404(
            payload.destination_wallet_id, resource_name="Destination Wallet"
        )
        self._assert_wallet_access(src, actor_id, actor_roles, write=True)
        self._assert_wallet_active(src)
        self._assert_wallet_active(dst)

        if src.currency != dst.currency:
            raise ValidationError(
                f"Currency mismatch: source is {src.currency}, destination is {dst.currency}."
            )

        transfer_ref = generate_reference("wtr")
        curr = Currency(src.currency)
        amount = validate_positive_amount(payload.amount, curr)
        self._enforce_debit_limits(src, amount)

        src_before = src.available_balance
        src_updated = self.wallets.atomic_adjust_balance(wallet=src, delta=-amount)
        debit_entry = WalletTransaction(
            wallet_id=src_updated.id,
            reference=generate_reference("wtx"),
            operation_type="debit",
            amount=amount,
            currency=src.currency,
            balance_before=src_before,
            balance_after=src_updated.available_balance,
            related_reference=transfer_ref,
            description=f"Transfer to {dst.wallet_reference}: {payload.description}",
        )

        dst_before = dst.available_balance
        dst_updated = self.wallets.atomic_adjust_balance(wallet=dst, delta=amount)
        credit_entry = WalletTransaction(
            wallet_id=dst_updated.id,
            reference=generate_reference("wtx"),
            operation_type="credit",
            amount=amount,
            currency=dst.currency,
            balance_before=dst_before,
            balance_after=dst_updated.available_balance,
            related_reference=transfer_ref,
            description=f"Transfer from {src.wallet_reference}: {payload.description}",
        )

        self.wallet_txs.create(debit_entry)
        self.wallet_txs.create(credit_entry)
        self.session.commit()
        return (
            WalletTransactionResponse.model_validate(debit_entry),
            WalletTransactionResponse.model_validate(credit_entry),
        )

    def update_limits(
        self,
        wallet_id: str,
        payload: WalletLimitsUpdateRequest,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
    ) -> WalletResponse:
        """Update wallet daily and monthly spending limits."""
        if payload.daily_limit > payload.monthly_limit:
            raise ValidationError("Daily limit cannot exceed monthly limit.")
        wallet = self.wallets.get_or_404(wallet_id, resource_name="Wallet")
        self._assert_wallet_access(wallet, actor_id, actor_roles, write=True)
        curr = Currency(wallet.currency)
        wallet.daily_limit = quantize_amount(payload.daily_limit, curr)
        wallet.monthly_limit = quantize_amount(payload.monthly_limit, curr)
        self.wallets.save(wallet)
        self.session.commit()
        return WalletResponse.model_validate(wallet)

    def update_status(
        self,
        wallet_id: str,
        payload: WalletStatusUpdateRequest,
    ) -> WalletResponse:
        """Administratively freeze, activate, or close a virtual wallet."""
        wallet = self.wallets.get_or_404(wallet_id, resource_name="Wallet")
        if payload.status == WalletStatus.CLOSED and wallet.available_balance > Decimal("0"):
            raise ConflictError("Cannot close a wallet with remaining available balance.")
        wallet.status = payload.status.value
        self.wallets.save(wallet)
        self.session.commit()
        return WalletResponse.model_validate(wallet)

    def generate_statement(
        self,
        wallet_id: str,
        *,
        actor_id: str,
        actor_roles: frozenset[str],
        days: int = 30,
    ) -> WalletStatementResponse:
        """Generate a periodic wallet statement summarizing credits, debits, and closing balance."""
        wallet = self.wallets.get_or_404(wallet_id, resource_name="Wallet")
        self._assert_wallet_access(wallet, actor_id, actor_roles, write=False)

        period_end = datetime.now(UTC)
        period_start = period_end - timedelta(days=days)
        entries, _ = self.wallet_txs.list_for_wallet(wallet.id, offset=0, limit=1000)
        in_period = [
            e
            for e in entries
            if (e.created_at.replace(tzinfo=UTC) if e.created_at.tzinfo is None else e.created_at)
            >= period_start
        ]
        credits = sum(
            (e.amount for e in in_period if e.operation_type == "credit"),
            Decimal("0.0000"),
        )
        debits = sum(
            (e.amount for e in in_period if e.operation_type == "debit"),
            Decimal("0.0000"),
        )
        return WalletStatementResponse(
            wallet=WalletResponse.model_validate(wallet),
            period_start=period_start,
            period_end=period_end,
            total_credits=credits,
            total_debits=debits,
            closing_balance=wallet.available_balance,
            entries=[WalletTransactionResponse.model_validate(e) for e in in_period],
        )
