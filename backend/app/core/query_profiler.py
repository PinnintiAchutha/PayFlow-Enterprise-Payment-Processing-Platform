"""SQLAlchemy query timing profiler, N+1 query detector, and schema index inspector."""

import threading
import time
from collections import Counter
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field

from sqlalchemy import event, inspect
from sqlalchemy.engine import Engine


@dataclass(frozen=True, slots=True)
class ExecutedQueryMetric:
    """Single SQL query timing observation captured under an active profile window."""

    statement: str
    duration_ms: float


@dataclass(frozen=True, slots=True)
class QueryProfileReport:
    """Summary of SQL query count, slow queries, and suspected N+1 repetitions."""

    total_queries: int
    total_duration_ms: float
    slow_queries: list[ExecutedQueryMetric] = field(default_factory=list)
    repeated_patterns: dict[str, int] = field(default_factory=dict)

    @property
    def has_potential_n_plus_one(self) -> bool:
        """Return True if any identical SQL pattern executed 5+ times in one scope."""
        return len(self.repeated_patterns) > 0


@dataclass(frozen=True, slots=True)
class TableIndexHealth:
    """Metadata audit verifying foreign-key columns and indexed tables."""

    table_name: str
    column_count: int
    index_count: int
    unindexed_fk_columns: list[str] = field(default_factory=list)


class SQLQueryProfiler:
    """Captures SQLAlchemy cursor execution timings and inspects database index coverage."""

    @staticmethod
    def normalize_sql(statement: str) -> str:
        """Collapse whitespace so identical prepared SQL statements group deterministically."""
        return " ".join(statement.split())

    @contextmanager
    def profile_engine(
        self,
        engine: Engine,
        *,
        slow_threshold_ms: float = 50.0,
        n_plus_one_threshold: int = 5,
    ) -> Generator[list[ExecutedQueryMetric], None, None]:
        """Attach temporary SQLAlchemy cursor hooks collecting timing metrics cleanly."""
        captured: list[ExecutedQueryMetric] = []
        timings = threading.local()

        def before_exec(_conn, _cursor, _stmt, _params, _context, _executemany) -> None:
            timings.start = time.perf_counter()

        def after_exec(_conn, _cursor, stmt, _params, _context, _executemany) -> None:
            start = getattr(timings, "start", None)
            elapsed_ms = (time.perf_counter() - start) * 1000.0 if start is not None else 0.0
            captured.append(
                ExecutedQueryMetric(
                    statement=self.normalize_sql(str(stmt)),
                    duration_ms=round(elapsed_ms, 3),
                )
            )

        event.listen(engine, "before_cursor_execute", before_exec)
        event.listen(engine, "after_cursor_execute", after_exec)
        try:
            yield captured
        finally:
            event.remove(engine, "before_cursor_execute", before_exec)
            event.remove(engine, "after_cursor_execute", after_exec)

    @classmethod
    def summarize(
        cls,
        metrics: list[ExecutedQueryMetric],
        *,
        slow_threshold_ms: float = 50.0,
        n_plus_one_threshold: int = 5,
    ) -> QueryProfileReport:
        """Aggregate captured query metrics into slow-query and N+1 repetition diagnostics."""
        total_ms = round(sum(m.duration_ms for m in metrics), 3)
        slow = [m for m in metrics if m.duration_ms >= slow_threshold_ms]
        counts = Counter(m.statement for m in metrics)
        repeated = {
            stmt: cnt for stmt, cnt in counts.items() if cnt >= max(2, n_plus_one_threshold)
        }
        return QueryProfileReport(
            total_queries=len(metrics),
            total_duration_ms=total_ms,
            slow_queries=slow,
            repeated_patterns=repeated,
        )

    @staticmethod
    def audit_index_coverage(engine: Engine) -> list[TableIndexHealth]:
        """Inspect connected database tables for FK columns lacking leading index coverage."""
        insp = inspect(engine)
        results: list[TableIndexHealth] = []
        for table_name in sorted(insp.get_table_names()):
            if table_name == "alembic_version":
                continue
            cols = insp.get_columns(table_name)
            indexes = insp.get_indexes(table_name)
            uniques = insp.get_unique_constraints(table_name)
            pk_cols = insp.get_pk_constraint(table_name).get("constrained_columns", [])

            indexed_leading: set[str] = set()
            if pk_cols:
                indexed_leading.add(pk_cols[0])
            for idx in indexes:
                col_names = idx.get("column_names") or []
                if col_names and col_names[0]:
                    indexed_leading.add(col_names[0])
            for uq in uniques:
                col_names = uq.get("column_names") or []
                if col_names and col_names[0]:
                    indexed_leading.add(col_names[0])

            fks = insp.get_foreign_keys(table_name)
            missing_fk_idx: list[str] = []
            for fk in fks:
                constrained = fk.get("constrained_columns") or []
                for col in constrained:
                    if col not in indexed_leading and col not in missing_fk_idx:
                        missing_fk_idx.append(col)

            results.append(
                TableIndexHealth(
                    table_name=table_name,
                    column_count=len(cols),
                    index_count=len(indexes),
                    unindexed_fk_columns=sorted(missing_fk_idx),
                )
            )
        return results
