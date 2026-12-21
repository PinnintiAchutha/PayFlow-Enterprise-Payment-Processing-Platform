"""Command-line interface for PayFlow operations, verification, seeding, and sweeps."""

import argparse
import json
from dataclasses import asdict
from typing import TextIO

from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.constants import Currency
from app.core.database import get_session_factory
from app.core.seeder import EnterpriseSeeder
from app.ledger.invariants import AccountingInvariantVerifier
from app.ledger.statements import FinancialStatementGenerator
from app.services.job_runner import (
    run_audit_retention_sweep,
    run_reconciliation_sweep,
    run_settlement_sweep,
)
from app.services.ledger_service import LedgerService


def build_parser() -> argparse.ArgumentParser:
    """Create argparse parser for all PayFlow administrative CLI subcommands."""
    parser = argparse.ArgumentParser(
        prog="payflow-cli",
        description="PayFlow Enterprise Payment Platform operations & verification CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed", help="Idempotently seed demo users, RBAC, merchants, and ledger")
    sub.add_parser("verify-audit", help="Verify SHA-256 hash chaining on audit_logs")
    sub.add_parser("verify-ledger", help="Verify double-entry ledger and wallet invariants")

    tb = sub.add_parser("trial-balance", help="Print currency trial balance")
    tb.add_argument("--currency", default="USD", choices=[c.value for c in Currency])

    bs = sub.add_parser("balance-sheet", help="Generate Balance Sheet report")
    bs.add_argument("--currency", default="USD", choices=[c.value for c in Currency])

    inc = sub.add_parser("income-statement", help="Generate Income Statement report")
    inc.add_argument("--currency", default="USD", choices=[c.value for c in Currency])

    stl = sub.add_parser("settlement-sweep", help="Batch unsettled transactions for merchants")
    stl.add_argument("--execute", action="store_true", help="Execute simulated payouts immediately")

    rec = sub.add_parser("reconciliation-sweep", help="Run automated gateway reconciliation")
    rec.add_argument("--lookback-hours", type=int, default=24)

    sub.add_parser("retention-purge", help="Purge expired audit log entries")
    return parser


def run_cli(
    argv: list[str] | None = None,
    *,
    session: Session | None = None,
    stdout: TextIO | None = None,
) -> int:
    """Execute CLI command returning process exit code (0 = OK, 1 = check failed)."""
    import sys

    out = stdout or sys.stdout
    parser = build_parser()
    args = parser.parse_args(argv)

    owns_session = session is None
    db = session if session is not None else get_session_factory()()

    try:
        exit_code = 0
        payload: dict[str, object]

        if args.command == "seed":
            res = EnterpriseSeeder(db).seed_all()
            payload = asdict(res)
        elif args.command == "verify-audit":
            res = AuditService(db).verify_hash_chain()
            payload = res.model_dump(mode="json")
            exit_code = 0 if res.is_valid else 1
        elif args.command == "verify-ledger":
            res = AccountingInvariantVerifier(db).verify_all()
            payload = {
                "checked_journal_batches": res.checked_journal_batches,
                "checked_ledger_accounts": res.checked_ledger_accounts,
                "checked_wallets": res.checked_wallets,
                "all_passed": res.all_passed,
                "violations": res.violations,
            }
            exit_code = 0 if res.all_passed else 1
        elif args.command == "trial-balance":
            tb = LedgerService(db).generate_trial_balance(Currency(args.currency))
            payload = tb.model_dump(mode="json")
            exit_code = 0 if tb.is_balanced else 1
        elif args.command == "balance-sheet":
            bs = FinancialStatementGenerator(db).generate_balance_sheet(Currency(args.currency))
            payload = {
                "currency": bs.currency.value,
                "total_assets": str(bs.total_assets),
                "total_liabilities": str(bs.total_liabilities),
                "total_equity_including_income": str(bs.total_equity_including_income),
                "is_balanced": bs.is_balanced,
            }
            exit_code = 0 if bs.is_balanced else 1
        elif args.command == "income-statement":
            inc = FinancialStatementGenerator(db).generate_income_statement(Currency(args.currency))
            payload = {
                "currency": inc.currency.value,
                "total_revenue": str(inc.total_revenue),
                "total_expenses": str(inc.total_expenses),
                "net_income": str(inc.net_income),
            }
        elif args.command == "settlement-sweep":
            payload = run_settlement_sweep(db, execute_immediately=args.execute)
        elif args.command == "reconciliation-sweep":
            payload = run_reconciliation_sweep(db, lookback_hours=args.lookback_hours)
        elif args.command == "retention-purge":
            payload = run_audit_retention_sweep(db)
        else:
            payload = {"error": f"Unknown command: {args.command}"}
            exit_code = 2

        out.write(json.dumps(payload, indent=2, default=str) + "\n")
        return exit_code
    finally:
        if owns_session:
            db.close()


if __name__ == "__main__":
    raise SystemExit(run_cli())
