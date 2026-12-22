"""Automated double-entry ledger and virtual wallet accounting invariant checks."""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import LedgerDirection
from app.models.finance_compliance import LedgerAccount, LedgerEntry
from app.models.payments_wallets import Wallet, WalletTransaction


@dataclass(frozen=True, slots=True)
class InvariantCheckReport:
    """Summary of accounting and wallet integrity invariants across the database."""

    checked_journal_batches: int
    checked_ledger_accounts: int
    checked_wallets: int
    violations: list[str] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        """Return True iff zero accounting or wallet violations were found."""
        return len(self.violations) == 0


class AccountingInvariantVerifier:
    """Reconciles double-entry journals, account balances, and wallet logs from raw entries."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def verify_all(self) -> InvariantCheckReport:
        """Run full invariant checks over ledger batches, ledger accounts, and wallets."""
        violations: list[str] = []

        entries = list(self.session.execute(select(LedgerEntry)).scalars().all())
        accounts = list(self.session.execute(select(LedgerAccount)).scalars().all())
        wallets = list(self.session.execute(select(Wallet)).scalars().all())
        wallet_txs = list(
            self.session.execute(
                select(WalletTransaction).order_by(
                    WalletTransaction.created_at.asc(), WalletTransaction.id.asc()
                )
            ).scalars().all()
        )

        # 1. Every journal batch must strictly satisfy SUM(debit) == SUM(credit)
        batch_totals: dict[str, list[Decimal]] = defaultdict(
            lambda: [Decimal("0.0000"), Decimal("0.0000")]
        )
        acct_totals: dict[str, list[Decimal]] = defaultdict(
            lambda: [Decimal("0.0000"), Decimal("0.0000")]
        )

        for entry in entries:
            idx = 0 if entry.direction == LedgerDirection.DEBIT.value else 1
            batch_totals[entry.journal_batch_id][idx] += entry.amount
            acct_totals[entry.account_id][idx] += entry.amount

        for batch_id, (dr, cr) in batch_totals.items():
            if dr != cr:
                violations.append(
                    f"Unbalanced journal batch {batch_id}: debits={dr} != credits={cr}"
                )

        # 2. Every LedgerAccount balance must equal normal-balance replay of entries
        for acct in accounts:
            dr, cr = acct_totals.get(acct.id, [Decimal("0.0000"), Decimal("0.0000")])
            expected = (
                (dr - cr)
                if acct.account_type in {"asset", "expense"}
                else (cr - dr)
            )
            if acct.balance != expected:
                violations.append(
                    f"Account {acct.account_code} balance drift: "
                    f"stored={acct.balance}, expected={expected}"
                )

        # 3. Every Wallet balance must reconcile against historical WalletTransaction entries
        txs_by_wallet: dict[str, list[WalletTransaction]] = defaultdict(list)
        for wtx in wallet_txs:
            txs_by_wallet[wtx.wallet_id].append(wtx)

        for wallet in wallets:
            running = Decimal("0.0000")
            for wtx in txs_by_wallet.get(wallet.id, []):
                if wtx.balance_before != running:
                    violations.append(
                        f"Wallet {wallet.wallet_reference} chain break at {wtx.reference}: "
                        f"before={wtx.balance_before}, expected={running}"
                    )
                if wtx.operation_type == "credit":
                    running += wtx.amount
                elif wtx.operation_type == "debit":
                    running -= wtx.amount
                if wtx.balance_after != running:
                    violations.append(
                        f"Wallet {wallet.wallet_reference} post-balance mismatch at {wtx.reference}"
                    )
            if wallet.available_balance != running and wallet.wallet_type != "seeded_static":
                # Only validate wallets that have movement logs or zero balance
                if txs_by_wallet.get(wallet.id) or wallet.available_balance != Decimal("0.0000"):
                    violations.append(
                        f"Wallet {wallet.wallet_reference} stored balance "
                        f"{wallet.available_balance} != transaction replay {running}"
                    )

        return InvariantCheckReport(
            checked_journal_batches=len(batch_totals),
            checked_ledger_accounts=len(accounts),
            checked_wallets=len(wallets),
            violations=violations,
        )
