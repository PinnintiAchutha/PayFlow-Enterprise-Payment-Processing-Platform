"""Multi-currency virtual wallet FX conversion engine with quote locking and slippage checks."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount, validate_positive_amount
from app.payments.fx_engine import FXConversionQuote, SimulatedFXRateEngine
from app.schemas.wallets import WalletOperationRequest
from app.wallets.service import WalletService


@dataclass(frozen=True, slots=True)
class LockedWalletFXQuote:
    """Short-lived locked FX conversion quote bound to source/target wallets."""

    quote_reference: str
    owner_user_id: str
    source_wallet_id: str
    target_wallet_id: str
    quote: FXConversionQuote
    min_target_amount: Decimal
    consumed: bool = False


@dataclass(frozen=True, slots=True)
class WalletFXConversionReceipt:
    """Immutable receipt capturing debit, credit, applied FX rate, and spread fee."""

    conversion_reference: str
    quote_reference: str
    source_wallet_id: str
    target_wallet_id: str
    source_currency: Currency
    target_currency: Currency
    debited_source_amount: Decimal
    credited_target_amount: Decimal
    fx_fee_target_amount: Decimal
    applied_rate: Decimal
    executed_at: datetime


class WalletMultiCurrencyConverter:
    """Coordinates quoted and atomic multi-currency conversions between virtual wallets."""

    def __init__(self, fx_engine: SimulatedFXRateEngine | None = None) -> None:
        self.fx_engine = fx_engine or SimulatedFXRateEngine()
        self._locked_quotes: dict[str, LockedWalletFXQuote] = {}

    def create_quote_lock(
        self,
        db: Session,
        *,
        owner_user_id: str,
        source_wallet_id: str,
        target_wallet_id: str,
        source_amount: Decimal | str,
        spread_bps: int | None = None,
        min_target_amount: Decimal | str | None = None,
    ) -> LockedWalletFXQuote:
        """Validate wallet ownership/currencies and issue a locked TTL-bounded FX quote."""
        if source_wallet_id == target_wallet_id:
            raise ValidationError("Source and target wallets must differ for FX conversion.")

        wallet_svc = WalletService(db)
        src_wallet = wallet_svc.wallets.get_or_404(source_wallet_id, resource_name="Wallet")
        tgt_wallet = wallet_svc.wallets.get_or_404(target_wallet_id, resource_name="Wallet")

        if src_wallet.owner_user_id != owner_user_id or tgt_wallet.owner_user_id != owner_user_id:
            raise ValidationError("Both wallets must belong to the authenticated principal.")

        src_curr = Currency(src_wallet.currency)
        tgt_curr = Currency(tgt_wallet.currency)
        if src_curr == tgt_curr:
            raise ValidationError(
                "Cross-currency conversion requires wallets with different currencies."
            )

        clean_amt = validate_positive_amount(source_amount, currency=src_curr)
        quote = self.fx_engine.quote_conversion(
            amount=clean_amt,
            source_currency=src_curr,
            target_currency=tgt_curr,
            spread_bps=spread_bps,
        )
        slippage_floor = (
            quantize_amount(min_target_amount, tgt_curr)
            if min_target_amount is not None
            else quote.net_converted_amount
        )
        if slippage_floor > quote.net_converted_amount:
            raise ValidationError(
                "Quoted net converted amount falls below caller min_target_amount slippage limit."
            )

        locked = LockedWalletFXQuote(
            quote_reference=quote.quote_reference,
            owner_user_id=owner_user_id,
            source_wallet_id=src_wallet.id,
            target_wallet_id=tgt_wallet.id,
            quote=quote,
            min_target_amount=slippage_floor,
            consumed=False,
        )
        self._locked_quotes[locked.quote_reference] = locked
        return locked

    def execute_locked_quote(
        self,
        db: Session,
        *,
        quote_reference: str,
        actor_user_id: str,
        actor_roles: frozenset[str] = frozenset({"customer"}),
        now: datetime | None = None,
    ) -> WalletFXConversionReceipt:
        """Atomically debit source wallet and credit target wallet using locked quote."""
        locked = self._locked_quotes.get(quote_reference)
        if locked is None:
            raise NotFoundError(
                "Locked FX quote not found.",
                details={"quote_reference": quote_reference},
            )
        if locked.owner_user_id != actor_user_id:
            raise ValidationError("FX quote belongs to a different wallet owner.")
        if locked.consumed:
            raise ConflictError("FX conversion quote has already been executed.")

        ts = now or datetime.now(UTC)
        if ts >= locked.quote.expires_at:
            raise ConflictError("FX conversion quote has expired; request a fresh quote.")

        conv_ref = generate_reference("wfx")
        wallet_svc = WalletService(db)
        src_curr = locked.quote.source_currency
        tgt_curr = locked.quote.target_currency

        wallet_svc.debit_wallet(
            locked.source_wallet_id,
            WalletOperationRequest(
                amount=locked.quote.source_amount,
                description=f"FX conversion out ({src_curr.value}->{tgt_curr.value})",
                related_reference=conv_ref,
            ),
            actor_id=actor_user_id,
            actor_roles=actor_roles,
            commit=False,
        )
        wallet_svc.credit_wallet(
            locked.target_wallet_id,
            WalletOperationRequest(
                amount=locked.quote.net_converted_amount,
                description=f"FX conversion in ({src_curr.value}->{tgt_curr.value})",
                related_reference=conv_ref,
            ),
            actor_id=actor_user_id,
            actor_roles=actor_roles,
            commit=False,
        )
        db.commit()

        self._locked_quotes[quote_reference] = LockedWalletFXQuote(
            quote_reference=locked.quote_reference,
            owner_user_id=locked.owner_user_id,
            source_wallet_id=locked.source_wallet_id,
            target_wallet_id=locked.target_wallet_id,
            quote=locked.quote,
            min_target_amount=locked.min_target_amount,
            consumed=True,
        )

        return WalletFXConversionReceipt(
            conversion_reference=conv_ref,
            quote_reference=quote_reference,
            source_wallet_id=locked.source_wallet_id,
            target_wallet_id=locked.target_wallet_id,
            source_currency=src_curr,
            target_currency=tgt_curr,
            debited_source_amount=locked.quote.source_amount,
            credited_target_amount=locked.quote.net_converted_amount,
            fx_fee_target_amount=locked.quote.fx_fee_target_amount,
            applied_rate=locked.quote.applied_rate,
            executed_at=ts,
        )
