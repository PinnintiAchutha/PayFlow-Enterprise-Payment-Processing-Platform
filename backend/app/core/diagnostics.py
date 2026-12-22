"""Deep system health, schema verification, ledger invariant, and audit diagnostics."""

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from app.audit.service import AuditService
from app.core.cache import get_cache_manager
from app.core.config import Settings, get_settings
from app.ledger.invariants import AccountingInvariantVerifier

REQUIRED_CORE_TABLES = (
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
    "notifications",
    "audit_logs",
    "api_clients",
    "api_usage_logs",
)


@dataclass(frozen=True, slots=True)
class ComponentDiagnostic:
    """Single subsystem health check outcome."""

    component: str
    healthy: bool
    latency_ms: float
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SystemDiagnosticsReport:
    """Aggregated platform diagnostics report across DB, schema, ledger, audit, and cache."""

    overall_healthy: bool
    environment: str
    checked_at: datetime
    components: list[ComponentDiagnostic] = field(default_factory=list)


class SystemDiagnosticsRunner:
    """Runs deep operational integrity checks across PayFlow subsystems."""

    def __init__(self, session: Session, *, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    def run_all(self) -> SystemDiagnosticsReport:
        """Execute DB latency, schema inspection, invariant, audit-chain, and cache probes."""
        components = [
            self._check_database(),
            self._check_schema_tables(),
            self._check_accounting_invariants(),
            self._check_audit_chain(),
            self._check_cache(),
        ]
        overall = all(c.healthy for c in components)
        return SystemDiagnosticsReport(
            overall_healthy=overall,
            environment=self.settings.environment.value,
            checked_at=datetime.now(UTC),
            components=components,
        )

    def _check_database(self) -> ComponentDiagnostic:
        start = time.perf_counter()
        try:
            self.session.execute(text("SELECT 1"))
            latency = round((time.perf_counter() - start) * 1000.0, 2)
            dialect = (
                self.session.bind.dialect.name if self.session.bind else "unknown"
            )
            return ComponentDiagnostic(
                component="database_connection",
                healthy=True,
                latency_ms=latency,
                details={"dialect": dialect},
            )
        except Exception as exc:
            latency = round((time.perf_counter() - start) * 1000.0, 2)
            return ComponentDiagnostic(
                component="database_connection",
                healthy=False,
                latency_ms=latency,
                details={"error": str(exc)},
            )

    def _check_schema_tables(self) -> ComponentDiagnostic:
        start = time.perf_counter()
        bind = self.session.get_bind()
        existing = set(inspect(bind).get_table_names())
        missing = [t for t in REQUIRED_CORE_TABLES if t not in existing]
        latency = round((time.perf_counter() - start) * 1000.0, 2)
        return ComponentDiagnostic(
            component="database_schema",
            healthy=len(missing) == 0,
            latency_ms=latency,
            details={"total_tables": len(existing), "missing_required": missing},
        )

    def _check_accounting_invariants(self) -> ComponentDiagnostic:
        start = time.perf_counter()
        report = AccountingInvariantVerifier(self.session).verify_all()
        latency = round((time.perf_counter() - start) * 1000.0, 2)
        return ComponentDiagnostic(
            component="accounting_invariants",
            healthy=report.all_passed,
            latency_ms=latency,
            details={
                "checked_journal_batches": report.checked_journal_batches,
                "checked_ledger_accounts": report.checked_ledger_accounts,
                "checked_wallets": report.checked_wallets,
                "violations_count": len(report.violations),
            },
        )

    def _check_audit_chain(self) -> ComponentDiagnostic:
        start = time.perf_counter()
        chain = AuditService(self.session, settings=self.settings).verify_hash_chain()
        latency = round((time.perf_counter() - start) * 1000.0, 2)
        return ComponentDiagnostic(
            component="audit_hash_chain",
            healthy=chain.is_valid,
            latency_ms=latency,
            details={
                "total_entries": chain.total_entries,
                "broken_at": chain.broken_at_reference,
            },
        )

    def _check_cache(self) -> ComponentDiagnostic:
        start = time.perf_counter()
        stats = get_cache_manager(self.settings).stats()
        latency = round((time.perf_counter() - start) * 1000.0, 2)
        return ComponentDiagnostic(
            component="cache_subsystem",
            healthy=True,
            latency_ms=latency,
            details={
                "backend": stats.backend,
                "enabled": stats.enabled,
                "size": stats.size,
            },
        )
