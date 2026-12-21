"""Double-entry Balance Sheet and Income Statement financial report generator."""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import Currency
from app.core.money import quantize_amount
from app.models.finance_compliance import LedgerAccount


@dataclass(frozen=True, slots=True)
class StatementAccountLine:
    """Single chart-of-accounts balance line on a financial statement."""

    account_code: str
    account_name: str
    account_type: str
    balance: Decimal


@dataclass(frozen=True, slots=True)
class IncomeStatementReport:
    """Profit & loss summary derived from revenue and expense ledger accounts."""

    currency: Currency
    generated_at: datetime
    total_revenue: Decimal
    total_expenses: Decimal
    net_income: Decimal
    revenue_lines: list[StatementAccountLine] = field(default_factory=list)
    expense_lines: list[StatementAccountLine] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class BalanceSheetReport:
    """Double-entry Balance Sheet verifying ``Assets == Liabilities + Equity + Net Income``."""

    currency: Currency
    generated_at: datetime
    total_assets: Decimal
    total_liabilities: Decimal
    total_equity_including_income: Decimal
    is_balanced: bool
    asset_lines: list[StatementAccountLine] = field(default_factory=list)
    liability_lines: list[StatementAccountLine] = field(default_factory=list)
    equity_lines: list[StatementAccountLine] = field(default_factory=list)


class FinancialStatementGenerator:
    """Builds GAAP-aligned accounting statements from immutable LedgerAccount balances."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _load_accounts(self, currency: Currency) -> list[LedgerAccount]:
        stmt = (
            select(LedgerAccount)
            .where(LedgerAccount.currency == currency.value)
            .order_by(LedgerAccount.account_code.asc())
        )
        return list(self.session.execute(stmt).scalars().all())

    def generate_income_statement(
        self,
        currency: Currency = Currency.USD,
    ) -> IncomeStatementReport:
        """Compute Revenue, Expense, and Net Income for a reporting currency."""
        accounts = self._load_accounts(currency)
        rev_lines: list[StatementAccountLine] = []
        exp_lines: list[StatementAccountLine] = []
        total_rev = Decimal("0")
        total_exp = Decimal("0")

        for acct in accounts:
            line = StatementAccountLine(
                account_code=acct.account_code,
                account_name=acct.account_name,
                account_type=acct.account_type,
                balance=quantize_amount(acct.balance, currency),
            )
            if acct.account_type == "revenue":
                rev_lines.append(line)
                total_rev += acct.balance
            elif acct.account_type == "expense":
                exp_lines.append(line)
                total_exp += acct.balance

        q_rev = quantize_amount(total_rev, currency)
        q_exp = quantize_amount(total_exp, currency)
        return IncomeStatementReport(
            currency=currency,
            generated_at=datetime.now(UTC),
            total_revenue=q_rev,
            total_expenses=q_exp,
            net_income=quantize_amount(q_rev - q_exp, currency),
            revenue_lines=rev_lines,
            expense_lines=exp_lines,
        )

    def generate_balance_sheet(
        self,
        currency: Currency = Currency.USD,
    ) -> BalanceSheetReport:
        """Build Balance Sheet verifying accounting equation holds to exact minor units."""
        accounts = self._load_accounts(currency)
        income = self.generate_income_statement(currency)

        assets: list[StatementAccountLine] = []
        liabilities: list[StatementAccountLine] = []
        equities: list[StatementAccountLine] = []
        total_assets = Decimal("0")
        total_liabilities = Decimal("0")
        total_equity = Decimal("0")

        for acct in accounts:
            line = StatementAccountLine(
                account_code=acct.account_code,
                account_name=acct.account_name,
                account_type=acct.account_type,
                balance=quantize_amount(acct.balance, currency),
            )
            if acct.account_type == "asset":
                assets.append(line)
                total_assets += acct.balance
            elif acct.account_type == "liability":
                liabilities.append(line)
                total_liabilities += acct.balance
            elif acct.account_type == "equity":
                equities.append(line)
                total_equity += acct.balance

        q_assets = quantize_amount(total_assets, currency)
        q_liab = quantize_amount(total_liabilities, currency)
        q_equity_total = quantize_amount(total_equity + income.net_income, currency)
        return BalanceSheetReport(
            currency=currency,
            generated_at=datetime.now(UTC),
            total_assets=q_assets,
            total_liabilities=q_liab,
            total_equity_including_income=q_equity_total,
            is_balanced=(q_assets == (q_liab + q_equity_total)),
            asset_lines=assets,
            liability_lines=liabilities,
            equity_lines=equities,
        )
