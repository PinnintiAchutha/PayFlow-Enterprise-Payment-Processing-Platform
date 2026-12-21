"""Unit tests for payflow_cli operational and compliance subcommands."""

import io
import json

from sqlalchemy.orm import Session

from app.cli.payflow_cli import run_cli
from app.models.finance_compliance import AuditLog


def test_payflow_cli_seed_verify_statements_and_sweeps(db_session: Session) -> None:
    # 1. Seed enterprise database cleanly via CLI
    buf = io.StringIO()
    assert run_cli(["seed"], session=db_session, stdout=buf) == 0
    seeded = json.loads(buf.getvalue())
    assert seeded["users_created"] >= 7
    assert seeded["merchants_created"] >= 2

    # 2. Verify audit hash chain
    buf = io.StringIO()
    assert run_cli(["verify-audit"], session=db_session, stdout=buf) == 0
    audit_out = json.loads(buf.getvalue())
    assert audit_out["is_valid"] is True

    # 3. Verify ledger & trial balance & GAAP statements
    buf = io.StringIO()
    assert run_cli(["verify-ledger"], session=db_session, stdout=buf) == 0
    assert json.loads(buf.getvalue())["all_passed"] is True

    buf = io.StringIO()
    assert run_cli(["trial-balance", "--currency", "USD"], session=db_session, stdout=buf) == 0
    assert json.loads(buf.getvalue())["is_balanced"] is True

    buf = io.StringIO()
    assert run_cli(["balance-sheet", "--currency", "USD"], session=db_session, stdout=buf) == 0
    assert json.loads(buf.getvalue())["is_balanced"] is True

    buf = io.StringIO()
    assert run_cli(["income-statement", "--currency", "USD"], session=db_session, stdout=buf) == 0
    assert "net_income" in json.loads(buf.getvalue())

    # 4. Settlement & retention sweeps
    buf = io.StringIO()
    assert run_cli(["settlement-sweep"], session=db_session, stdout=buf) == 0
    assert json.loads(buf.getvalue())["merchants_scanned"] >= 2

    buf = io.StringIO()
    assert run_cli(["retention-purge"], session=db_session, stdout=buf) == 0
    assert json.loads(buf.getvalue())["purged_entries"] == 0

    # 5. CLI returns non-zero exit code when audit chain tampering is detected
    row = db_session.query(AuditLog).first()
    if row is not None:
        row.entry_hash = "deadbeef" * 8
        db_session.flush()
        buf = io.StringIO()
        assert run_cli(["verify-audit"], session=db_session, stdout=buf) == 1
        assert json.loads(buf.getvalue())["is_valid"] is False
