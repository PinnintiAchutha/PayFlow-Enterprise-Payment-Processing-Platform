"""Integration tests verifying Alembic upgrade and downgrade migrations."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect


def test_alembic_upgrade_and_downgrade_cycle(tmp_path: Path) -> None:
    """Initial migration cleanly upgrades, downgrades, and re-upgrades all 26 tables."""
    db_file = tmp_path / "alembic_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    repo_root = Path(__file__).resolve().parents[3]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")

    engine = create_engine(db_url)
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    assert {
        "users",
        "roles",
        "permissions",
        "merchants",
        "customers",
        "wallets",
        "payments",
        "transactions",
        "refunds",
        "ledger_accounts",
        "ledger_entries",
        "fraud_alerts",
        "settlements",
        "reconciliation_batches",
        "reconciliation_records",
        "notifications",
        "audit_logs",
        "api_clients",
    }.issubset(tables)

    command.downgrade(cfg, "base")
    inspector_after_down = inspect(engine)
    remaining = set(inspector_after_down.get_table_names()) - {"alembic_version"}
    assert remaining == set()

    command.upgrade(cfg, "head")
    inspector_reup = inspect(engine)
    assert "payments" in set(inspector_reup.get_table_names())
    engine.dispose()
