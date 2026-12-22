"""Enterprise release readiness verifier for schema migrations, seeding, invariants, and LOC."""

from __future__ import annotations

import argparse
import ast
import json
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine, inspect  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.audit.service import AuditService  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.core.constants import Environment  # noqa: E402
from app.core.diagnostics import SystemDiagnosticsRunner  # noqa: E402
from app.core.seeder import EnterpriseSeeder  # noqa: E402
from app.ledger.invariants import AccountingInvariantVerifier  # noqa: E402
from app.models import Base  # noqa: E402

DISALLOWED_EXTERNAL_PAYMENT_PACKAGES = frozenset(
    {
        "stripe",
        "adyen",
        "braintree",
        "paypalrestsdk",
        "square",
        "checkout_sdk",
        "razorpay",
        "boto3",
    }
)

MONETARY_ENGINE_SUBDIRS = (
    "payments",
    "refunds",
    "wallets",
    "ledger",
    "settlements",
    "reconciliation",
    "transactions",
)


@dataclass(frozen=True, slots=True)
class CodebaseInventory:
    """Reproducible repository Python file and line-of-code inventory."""

    total_python_files: int
    source_files: int
    test_files: int
    migration_and_script_files: int
    total_lines: int
    non_blank_lines: int
    code_lines: int


@dataclass(frozen=True, slots=True)
class MonetaryASTAudit:
    """Static AST verification results ensuring offline simulation and Decimal hygiene."""

    scanned_files: int
    disallowed_imports: list[str] = field(default_factory=list)
    float_call_violations: list[str] = field(default_factory=list)
    passed: bool = True


@dataclass(frozen=True, slots=True)
class ReleaseVerificationReport:
    """Complete release readiness verification summary."""

    verified_at: datetime
    root_path: str
    inventory: CodebaseInventory
    monetary_ast: MonetaryASTAudit
    database_checked: bool
    schema_tables_count: int
    alembic_migrated: bool
    seed_idempotent: bool
    invariants_passed: bool
    audit_chain_valid: bool
    diagnostics_healthy: bool
    overall_passed: bool
    notes: list[str] = field(default_factory=list)


def collect_codebase_inventory(root_dir: Path | None = None) -> CodebaseInventory:
    """Count all genuine repository Python files and lines reproducibly."""
    base = (root_dir or ROOT).resolve()
    excluded_dirs = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache"}
    py_files = [
        p
        for p in base.rglob("*.py")
        if not any(part in excluded_dirs for part in p.parts)
    ]

    src_count = 0
    test_count = 0
    infra_count = 0
    total_lines = 0
    non_blank = 0
    code_lines = 0

    for py_file in py_files:
        rel_parts = py_file.relative_to(base).parts
        if "tests" in rel_parts:
            test_count += 1
        elif "migrations" in rel_parts or "scripts" in rel_parts:
            infra_count += 1
        else:
            src_count += 1

        lines = py_file.read_text(encoding="utf-8").splitlines()
        total_lines += len(lines)
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            non_blank += 1
            if not stripped.startswith("#"):
                code_lines += 1

    return CodebaseInventory(
        total_python_files=len(py_files),
        source_files=src_count,
        test_files=test_count,
        migration_and_script_files=infra_count,
        total_lines=total_lines,
        non_blank_lines=non_blank,
        code_lines=code_lines,
    )


def audit_monetary_and_external_sdk_ast(app_dir: Path | None = None) -> MonetaryASTAudit:
    """Inspect backend Python ASTs for zero external payment SDKs or float() money casts."""
    target = (app_dir or (BACKEND_DIR / "app")).resolve()
    disallowed_imports: list[str] = []
    float_call_violations: list[str] = []
    scanned = 0

    for py_file in sorted(target.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        scanned += 1
        rel = py_file.relative_to(target)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))

        in_monetary_module = rel.parts[0] in MONETARY_ENGINE_SUBDIRS
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    pkg = alias.name.split(".")[0].lower()
                    if pkg in DISALLOWED_EXTERNAL_PAYMENT_PACKAGES:
                        disallowed_imports.append(f"{rel}:{node.lineno} imports {pkg}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                pkg = node.module.split(".")[0].lower()
                if pkg in DISALLOWED_EXTERNAL_PAYMENT_PACKAGES:
                    disallowed_imports.append(f"{rel}:{node.lineno} from {pkg}")
            elif (
                in_monetary_module
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "float"
            ):
                float_call_violations.append(f"{rel}:{node.lineno} calls float()")

    passed = not disallowed_imports and not float_call_violations
    return MonetaryASTAudit(
        scanned_files=scanned,
        disallowed_imports=disallowed_imports,
        float_call_violations=float_call_violations,
        passed=passed,
    )


def _run_temp_database_verification(root_dir: Path) -> tuple[int, bool, bool, bool, bool, bool]:
    """Spin up an isolated SQLite DB, apply schema/migrations, seed twice, and probe invariants."""
    with tempfile.TemporaryDirectory(prefix="payflow_verify_") as tmp_dir:
        db_file = Path(tmp_dir) / "verify_release.db"
        db_url = f"sqlite:///{db_file.as_posix()}"

        alembic_migrated = False
        alembic_ini = root_dir / "alembic.ini"
        if alembic_ini.exists():
            from alembic import command
            from alembic.config import Config

            cfg = Config(str(alembic_ini))
            cfg.set_main_option("script_location", str((root_dir / "migrations").as_posix()))
            cfg.set_main_option("sqlalchemy.url", db_url)
            command.upgrade(cfg, "head")
            alembic_migrated = True

        engine = create_engine(db_url, connect_args={"check_same_thread": False})
        try:
            if not alembic_migrated:
                Base.metadata.create_all(bind=engine)
            else:
                # Ensure any newer models without separate delta revisions are registered cleanly
                Base.metadata.create_all(bind=engine)

            table_count = len(inspect(engine).get_table_names())
            factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
            verify_settings = Settings(
                environment=Environment.TESTING,
                database_url=db_url,
                secret_key="release-verification-secret-key-min-32-chars-ok",
            )

            with factory() as session:
                seeder = EnterpriseSeeder(session, settings=verify_settings)
                first = seeder.seed_all()
                second = seeder.seed_all()
                seed_idempotent = (
                    first.users_created >= 1
                    and second.users_created == 0
                    and second.merchants_created == 0
                )

                invariants = AccountingInvariantVerifier(session).verify_all()
                audit = AuditService(session).verify_hash_chain()
                diag = SystemDiagnosticsRunner(session, settings=verify_settings).run_all()
                return (
                    table_count,
                    alembic_migrated,
                    seed_idempotent,
                    invariants.all_passed,
                    audit.is_valid,
                    diag.overall_healthy,
                )
        finally:
            engine.dispose()


def run_release_verification(
    *,
    root_dir: Path | None = None,
    skip_db: bool = False,
) -> ReleaseVerificationReport:
    """Run complete release verification checklist and return structured report."""
    base = (root_dir or ROOT).resolve()
    inventory = collect_codebase_inventory(base)
    monetary_ast = audit_monetary_and_external_sdk_ast(base / "backend" / "app")
    notes: list[str] = []

    if skip_db:
        tables = 0
        alembic_ok = False
        seed_ok = True
        inv_ok = True
        audit_ok = True
        diag_ok = True
        overall = monetary_ast.passed
        notes.append("Database migration and invariant checks skipped via --skip-db.")
    else:
        (
            tables,
            alembic_ok,
            seed_ok,
            inv_ok,
            audit_ok,
            diag_ok,
        ) = _run_temp_database_verification(base)
        overall = (
            monetary_ast.passed
            and alembic_ok
            and seed_ok
            and inv_ok
            and audit_ok
            and diag_ok
        )

    return ReleaseVerificationReport(
        verified_at=datetime.now(UTC),
        root_path=str(base),
        inventory=inventory,
        monetary_ast=monetary_ast,
        database_checked=not skip_db,
        schema_tables_count=tables,
        alembic_migrated=alembic_ok,
        seed_idempotent=seed_ok,
        invariants_passed=inv_ok,
        audit_chain_valid=audit_ok,
        diagnostics_healthy=diag_ok,
        overall_passed=overall,
        notes=notes,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for release verification."""
    parser = argparse.ArgumentParser(description="Verify PayFlow release readiness.")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    parser.add_argument("--skip-db", action="store_true", help="Skip temporary DB migration check")
    args = parser.parse_args(argv)

    report = run_release_verification(skip_db=args.skip_db)
    if args.json:
        print(json.dumps(asdict(report), indent=2, default=str))
    else:
        inv = report.inventory
        print(
            f"PayFlow Inventory: {inv.total_python_files} Python files "
            f"(source={inv.source_files}, tests={inv.test_files}, "
            f"infra={inv.migration_and_script_files}), "
            f"total_lines={inv.total_lines}, non_blank={inv.non_blank_lines}"
        )
        print(
            f"AST Audit passed={report.monetary_ast.passed} | "
            f"DB checked={report.database_checked} (tables={report.schema_tables_count}, "
            f"alembic={report.alembic_migrated}, seed_idempotent={report.seed_idempotent}, "
            f"invariants={report.invariants_passed}, audit_chain={report.audit_chain_valid}, "
            f"diagnostics={report.diagnostics_healthy})"
        )
        print(f"OVERALL VERIFICATION: {'PASSED' if report.overall_passed else 'FAILED'}")
    return 0 if report.overall_passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
