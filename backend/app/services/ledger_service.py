"""Double-entry accounting and trial balance verification service."""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.constants import Currency, LedgerDirection
from app.core.exceptions import ConflictError, NotFoundError, ValidationError
from app.core.identifiers import generate_reference
from app.core.money import quantize_amount
from app.models.finance_compliance import LedgerAccount, LedgerEntry
from app.repositories.ledger import LedgerAccountRepository, LedgerEntryRepository
from app.schemas.ledger import (
    JournalLineInput,
    JournalPostRequest,
    LedgerAccountCreateRequest,
    LedgerAccountResponse,
    LedgerEntryResponse,
    TrialBalanceLine,
    TrialBalanceResponse,
)
from app.services.base import BaseService

_SYSTEM_ACCOUNTS: tuple[tuple[str, str, str], ...] = (
    ("ASSET_PLATFORM_CLEARING", "Platform Clearing Asset", "asset"),
    ("ASSET_SETTLEMENT_TRANSIT", "Settlement In-Transit Asset", "asset"),
    ("LIAB_CUSTOMER_WALLETS", "Customer Virtual Wallets Liability", "liability"),
    ("LIAB_MERCHANT_PAYABLES", "Merchant Payables Liability", "liability"),
    ("REV_PLATFORM_FEES", "Platform Processing Fee Revenue", "revenue"),
    ("EXP_GATEWAY_FEES", "Simulated Gateway Processing Expense", "expense"),
)


class LedgerService(BaseService):
    """Enforces balanced double-entry bookkeeping across all PayFlow financial events."""

    def __init__(self, session: Session) -> None:
        super().__init__(session)
        self.accounts = LedgerAccountRepository(session)
        self.entries = LedgerEntryRepository(session)

    def ensure_system_accounts(self, currency: Currency) -> dict[str, LedgerAccount]:
        """Idempotently provision standard chart of accounts for a currency."""
        resolved: dict[str, LedgerAccount] = {}
        for prefix, name, acct_type in _SYSTEM_ACCOUNTS:
            code = f"{prefix}_{currency.value}"
            acct = self.accounts.get_by_code(code)
            if acct is None:
                acct = LedgerAccount(
                    account_code=code,
                    account_name=f"{name} ({currency.value})",
                    account_type=acct_type,
                    currency=currency.value,
                    balance=Decimal("0.0000"),
                )
                self.accounts.create(acct)
            resolved[prefix] = acct
        return resolved

    def create_account(self, payload: LedgerAccountCreateRequest) -> LedgerAccountResponse:
        """Create a new custom chart of accounts entry."""
        if self.accounts.get_by_code(payload.account_code) is not None:
            raise ConflictError(f"Ledger account '{payload.account_code}' already exists.")
        account = LedgerAccount(
            account_code=payload.account_code,
            account_name=payload.account_name,
            account_type=payload.account_type,
            currency=payload.currency.value,
            merchant_id=payload.merchant_id,
            balance=Decimal("0.0000"),
        )
        self.accounts.create(account)
        self.session.commit()
        return LedgerAccountResponse.model_validate(account)

    def post_journal(
        self,
        payload: JournalPostRequest,
        *,
        commit: bool = True,
    ) -> list[LedgerEntryResponse]:
        """Validate and atomically post a balanced double-entry journal batch."""
        curr = payload.currency
        total_debits = Decimal("0.0000")
        total_credits = Decimal("0.0000")

        resolved_lines: list[tuple[LedgerAccount, LedgerDirection, Decimal, str]] = []
        for line in payload.lines:
            account = self.accounts.get_by_code(line.account_code)
            if account is None:
                raise NotFoundError(
                    f"Ledger account '{line.account_code}' not found.",
                    details={"account_code": line.account_code},
                )
            if account.currency != curr.value:
                raise ValidationError(
                    f"Account '{line.account_code}' currency ({account.currency}) "
                    f"does not match journal currency ({curr.value})."
                )
            amt = quantize_amount(line.amount, curr)
            if amt <= Decimal("0"):
                raise ValidationError("Journal line amount must be positive.")

            if line.direction == LedgerDirection.DEBIT:
                total_debits += amt
            else:
                total_credits += amt
            resolved_lines.append((account, line.direction, amt, line.description))

        if total_debits != total_credits:
            raise ValidationError(
                "Double-entry journal is unbalanced: total debits must equal total credits.",
                details={
                    "total_debits": str(total_debits),
                    "total_credits": str(total_credits),
                },
            )

        batch_id = generate_reference("jnl")
        created_entries: list[LedgerEntry] = []
        for account, direction, amt, desc in resolved_lines:
            self.accounts.apply_posting(account=account, direction=direction, amount=amt)
            entry = LedgerEntry(
                entry_reference=generate_reference("ldg"),
                journal_batch_id=batch_id,
                account_id=account.id,
                direction=direction.value,
                amount=amt,
                currency=curr.value,
                reference_type=payload.reference_type,
                reference_id=payload.reference_id,
                description=desc,
            )
            self.entries.create(entry)
            created_entries.append(entry)

        if commit:
            self.session.commit()
        return [LedgerEntryResponse.model_validate(e) for e in created_entries]

    def record_payment_capture_journal(
        self,
        *,
        payment_reference: str,
        gross_amount: Decimal,
        fee_amount: Decimal,
        net_amount: Decimal,
        currency: Currency,
        commit: bool = False,
    ) -> list[LedgerEntryResponse]:
        """Post balanced 3-way payment capture journal (Clearing Dr, Merchant Cr, Fee Cr)."""
        self.ensure_system_accounts(currency)
        lines = [
            JournalLineInput(
                account_code=f"ASSET_PLATFORM_CLEARING_{currency.value}",
                direction=LedgerDirection.DEBIT,
                amount=gross_amount,
                description=f"Payment capture clearing for {payment_reference}",
            ),
            JournalLineInput(
                account_code=f"LIAB_MERCHANT_PAYABLES_{currency.value}",
                direction=LedgerDirection.CREDIT,
                amount=net_amount,
                description=f"Merchant payable accrual for {payment_reference}",
            ),
        ]
        if fee_amount > Decimal("0"):
            lines.append(
                JournalLineInput(
                    account_code=f"REV_PLATFORM_FEES_{currency.value}",
                    direction=LedgerDirection.CREDIT,
                    amount=fee_amount,
                    description=f"Platform fee earned on {payment_reference}",
                )
            )
        return self.post_journal(
            JournalPostRequest(
                currency=currency,
                reference_type="payment_capture",
                reference_id=payment_reference,
                lines=lines,
            ),
            commit=commit,
        )

    def record_refund_journal(
        self,
        *,
        refund_reference: str,
        refund_amount: Decimal,
        currency: Currency,
        commit: bool = False,
    ) -> list[LedgerEntryResponse]:
        """Post balanced refund reversal journal (Merchant Payable Dr, Clearing Cr)."""
        self.ensure_system_accounts(currency)
        return self.post_journal(
            JournalPostRequest(
                currency=currency,
                reference_type="refund",
                reference_id=refund_reference,
                lines=[
                    JournalLineInput(
                        account_code=f"LIAB_MERCHANT_PAYABLES_{currency.value}",
                        direction=LedgerDirection.DEBIT,
                        amount=refund_amount,
                        description=f"Merchant payable reduction for refund {refund_reference}",
                    ),
                    JournalLineInput(
                        account_code=f"ASSET_PLATFORM_CLEARING_{currency.value}",
                        direction=LedgerDirection.CREDIT,
                        amount=refund_amount,
                        description=f"Clearing outflow for refund {refund_reference}",
                    ),
                ],
            ),
            commit=commit,
        )

    def record_settlement_payout_journal(
        self,
        *,
        settlement_reference: str,
        payout_amount: Decimal,
        currency: Currency,
        commit: bool = False,
    ) -> list[LedgerEntryResponse]:
        """Post balanced merchant settlement payout journal."""
        self.ensure_system_accounts(currency)
        return self.post_journal(
            JournalPostRequest(
                currency=currency,
                reference_type="settlement",
                reference_id=settlement_reference,
                lines=[
                    JournalLineInput(
                        account_code=f"LIAB_MERCHANT_PAYABLES_{currency.value}",
                        direction=LedgerDirection.DEBIT,
                        amount=payout_amount,
                        description=f"Settle merchant payable {settlement_reference}",
                    ),
                    JournalLineInput(
                        account_code=f"ASSET_SETTLEMENT_TRANSIT_{currency.value}",
                        direction=LedgerDirection.CREDIT,
                        amount=payout_amount,
                        description=f"Payout transit release {settlement_reference}",
                    ),
                ],
            ),
            commit=commit,
        )

    def generate_trial_balance(self, currency: Currency = Currency.USD) -> TrialBalanceResponse:
        """Compute full trial balance for a currency and verify debits == credits."""
        accounts = self.accounts.list_by_currency(currency.value)
        lines: list[TrialBalanceLine] = []
        grand_debits = Decimal("0.0000")
        grand_credits = Decimal("0.0000")

        for acct in accounts:
            dr = self.entries.sum_by_direction(acct.id, LedgerDirection.DEBIT)
            cr = self.entries.sum_by_direction(acct.id, LedgerDirection.CREDIT)
            grand_debits += dr
            grand_credits += cr
            lines.append(
                TrialBalanceLine(
                    account_code=acct.account_code,
                    account_name=acct.account_name,
                    account_type=acct.account_type,
                    currency=acct.currency,
                    total_debits=dr,
                    total_credits=cr,
                    net_balance=acct.balance,
                )
            )

        return TrialBalanceResponse(
            currency=currency.value,
            total_debits=grand_debits,
            total_credits=grand_credits,
            is_balanced=grand_debits == grand_credits,
            accounts=lines,
        )
