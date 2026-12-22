"""Static AST and pattern security compliance scanner for PayFlow codebase."""

from __future__ import annotations

import argparse
import ast
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

DANGEROUS_CALL_NAMES = frozenset({"eval", "exec"})
DANGEROUS_ATTR_CALLS = frozenset(
    {
        ("pickle", "loads"),
        ("pickle", "load"),
        ("marshal", "loads"),
        ("yaml", "unsafe_load"),
        ("hashlib", "md5"),
        ("hashlib", "sha1"),
    }
)
FORBIDDEN_RESPONSE_FIELDS = frozenset(
    {
        "password_hash",
        "hashed_password",
        "cvv",
        "cvv2",
        "card_number",
        "pan",
        "pin_hash",
    }
)
LIVE_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("live_stripe_key", re.compile(r"\bsk_live_[A-Za-z0-9]{12,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_pem_block", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
)


@dataclass(frozen=True, slots=True)
class SecurityFinding:
    """Single security audit finding with file location and severity."""

    rule_id: str
    severity: str
    file_path: str
    line: int
    detail: str


@dataclass(frozen=True, slots=True)
class SecurityAuditReport:
    """Aggregated static security scan output."""

    scanned_at: datetime
    scanned_files: int
    findings: list[SecurityFinding] = field(default_factory=list)
    passed: bool = True


def _scan_python_ast(
    py_file: Path,
    rel_path: str,
    findings: list[SecurityFinding],
) -> None:
    content = py_file.read_text(encoding="utf-8")
    tree = ast.parse(content, filename=str(py_file))

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in DANGEROUS_CALL_NAMES:
                findings.append(
                    SecurityFinding(
                        rule_id="SEC-AST-001",
                        severity="CRITICAL",
                        file_path=rel_path,
                        line=node.lineno,
                        detail=f"Dangerous dynamic execution call '{node.func.id}()'",
                    )
                )
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                pair = (node.func.value.id, node.func.attr)
                if pair in DANGEROUS_ATTR_CALLS:
                    findings.append(
                        SecurityFinding(
                            rule_id="SEC-AST-002",
                            severity="HIGH",
                            file_path=rel_path,
                            line=node.lineno,
                            detail=f"Disallowed unsafe function call '{pair[0]}.{pair[1]}()'",
                        )
                    )
                if node.func.value.id == "subprocess":
                    for kw in node.keywords:
                        if (
                            kw.arg == "shell"
                            and isinstance(kw.value, ast.Constant)
                            and kw.value.value is True
                        ):
                            findings.append(
                                SecurityFinding(
                                    rule_id="SEC-AST-003",
                                    severity="CRITICAL",
                                    file_path=rel_path,
                                    line=node.lineno,
                                    detail="subprocess invoked with shell=True",
                                )
                            )
            # Detect SQL text(f"...") interpolation
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "text"
                and node.args
                and isinstance(node.args[0], ast.JoinedStr)
            ):
                findings.append(
                    SecurityFinding(
                        rule_id="SEC-SQL-001",
                        severity="CRITICAL",
                        file_path=rel_path,
                        line=node.lineno,
                        detail="SQL text() called with f-string interpolation",
                    )
                )

        # Ensure API Response Pydantic schemas never expose raw secrets or cardholder data
        if (
            isinstance(node, ast.ClassDef)
            and node.name.endswith("Response")
            and "schemas" in py_file.parts
        ):
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    if stmt.target.id.lower() in FORBIDDEN_RESPONSE_FIELDS:
                        findings.append(
                            SecurityFinding(
                                rule_id="SEC-PCI-001",
                                severity="CRITICAL",
                                file_path=rel_path,
                                line=stmt.lineno,
                                detail=(
                                    f"Response schema '{node.name}' exposes forbidden field "
                                    f"'{stmt.target.id}'"
                                ),
                            )
                        )


def run_security_audit(target_dir: Path | None = None) -> SecurityAuditReport:
    """Scan Python modules under target_dir for security anti-patterns and secret leaks."""
    base = (target_dir or (ROOT / "backend" / "app")).resolve()
    findings: list[SecurityFinding] = []
    scanned = 0

    for py_file in sorted(base.rglob("*.py")):
        if "__pycache__" in py_file.parts:
            continue
        scanned += 1
        rel = str(py_file.relative_to(base)).replace("\\", "/")
        _scan_python_ast(py_file, rel, findings)

        raw = py_file.read_text(encoding="utf-8")
        for lineno, line in enumerate(raw.splitlines(), start=1):
            for rule_name, pattern in LIVE_SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(
                        SecurityFinding(
                            rule_id=f"SEC-SECRET-{rule_name.upper()}",
                            severity="CRITICAL",
                            file_path=rel,
                            line=lineno,
                            detail=f"Matched forbidden credential pattern: {rule_name}",
                        )
                    )

    return SecurityAuditReport(
        scanned_at=datetime.now(UTC),
        scanned_files=scanned,
        findings=findings,
        passed=len(findings) == 0,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for static security compliance audit."""
    parser = argparse.ArgumentParser(description="PayFlow static security compliance scanner.")
    parser.add_argument("--json", action="store_true", help="Print JSON findings report")
    parser.add_argument("--target", type=Path, default=None, help="Directory to scan")
    args = parser.parse_args(argv)

    report = run_security_audit(args.target)
    if args.json:
        print(json.dumps(asdict(report), indent=2, default=str))
    else:
        print(
            f"Scanned {report.scanned_files} Python modules -> "
            f"findings={len(report.findings)}, passed={report.passed}"
        )
        for finding in report.findings:
            print(
                f"  [{finding.severity}] {finding.rule_id} "
                f"{finding.file_path}:{finding.line} - {finding.detail}"
            )
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
