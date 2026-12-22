"""Tests verifying PayFlow release readiness, AST security audit, and OpenAPI exporter."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import export_openapi  # noqa: E402
import security_audit_scan  # noqa: E402
import verify_release  # noqa: E402


def test_release_verification_checks_pass_end_to_end() -> None:
    """Confirm codebase inventory, monetary AST audit, Alembic migrations, and invariants pass."""
    report = verify_release.run_release_verification(root_dir=ROOT, skip_db=False)
    assert report.overall_passed is True
    assert report.monetary_ast.passed is True
    assert report.monetary_ast.disallowed_imports == []
    assert report.monetary_ast.float_call_violations == []
    assert report.alembic_migrated is True
    assert report.schema_tables_count >= 24
    assert report.seed_idempotent is True
    assert report.invariants_passed is True
    assert report.audit_chain_valid is True
    assert report.diagnostics_healthy is True
    assert report.inventory.total_python_files >= 300
    assert report.inventory.source_files >= 180
    assert report.inventory.test_files >= 120
    assert verify_release.main(["--skip-db", "--json"]) == 0


def test_monetary_ast_audit_flags_external_sdks_and_float_calls(tmp_path: Path) -> None:
    """Verify AST verifier catches forbidden third-party payment SDKs or float() casts."""
    app_pkg = tmp_path / "app"
    payments_dir = app_pkg / "payments"
    payments_dir.mkdir(parents=True)
    (payments_dir / "bad_module.py").write_text(
        "import stripe\n\ndef compute(val: str) -> float:\n    return float(val)\n",
        encoding="utf-8",
    )

    audit = verify_release.audit_monetary_and_external_sdk_ast(app_pkg)
    assert audit.passed is False
    assert any("stripe" in item for item in audit.disallowed_imports)
    assert any("float()" in item for item in audit.float_call_violations)


def test_security_audit_passes_clean_repo_and_catches_anti_patterns(tmp_path: Path) -> None:
    """Confirm PayFlow passes static security scan and flags injected vulnerabilities."""
    clean_report = security_audit_scan.run_security_audit(ROOT / "backend" / "app")
    assert clean_report.passed is True, f"Unexpected findings: {clean_report.findings}"
    assert clean_report.scanned_files >= 170

    vuln_root = tmp_path / "schemas"
    vuln_root.mkdir(parents=True)
    (vuln_root / "unsafe.py").write_text(
        "import hashlib\n"
        "import subprocess\n"
        "class BadResponse:\n"
        "    password_hash: str\n"
        "def bad_sql(db, term):\n"
        "    return text(f'SELECT * FROM users WHERE name={term}')\n"
        "def bad_exec(code):\n"
        "    return eval(code)\n"
        "def bad_hash(v):\n"
        "    return hashlib.md5(v).hexdigest()\n"
        "def bad_cmd():\n"
        "    subprocess.run('echo hi', shell=True)\n",
        encoding="utf-8",
    )

    bad_report = security_audit_scan.run_security_audit(tmp_path)
    assert bad_report.passed is False
    rule_ids = {f.rule_id for f in bad_report.findings}
    assert {"SEC-AST-001", "SEC-AST-002", "SEC-AST-003", "SEC-SQL-001", "SEC-PCI-001"}.issubset(
        rule_ids
    )
    assert security_audit_scan.main(["--target", str(tmp_path)]) == 1


def test_openapi_exporter_validates_and_writes_artifacts(tmp_path: Path) -> None:
    """Verify OpenAPI catalog generation validates endpoints and exports JSON + Markdown."""
    summary = export_openapi.extract_openapi_catalog()
    assert summary.path_count >= 50
    assert summary.operation_count >= 75
    assert "BearerAuth" in summary.security_schemes
    assert "APIKeyAuth" in summary.security_schemes
    assert "| Method | Path | Summary | Auth |" in summary.markdown_catalog

    json_path = tmp_path / "openapi.json"
    md_path = tmp_path / "endpoints.md"
    exit_code = export_openapi.main(
        ["--json-out", str(json_path), "--md-out", str(md_path)]
    )
    assert exit_code == 0
    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed["openapi"].startswith("3.")
    assert "## Payment Processing" in md_path.read_text(encoding="utf-8")
