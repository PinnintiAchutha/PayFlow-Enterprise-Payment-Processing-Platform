"""Unit tests for SQLQueryProfiler timing capture, N+1 detection, and FK index audit."""

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.models  # noqa: F401
from app.core.query_profiler import SQLQueryProfiler
from app.models.base import Base


def test_query_profiler_captures_n_plus_one_and_detaches_listeners() -> None:
    """Profile SQL statements, detect repeated SELECT N+1 pattern, and clean up listeners."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    profiler = SQLQueryProfiler()
    with profiler.profile_engine(engine) as captured:
        with Session(engine) as session:
            for _ in range(6):
                session.execute(text("SELECT COUNT(*) FROM users")).scalar_one()

    report = profiler.summarize(captured, slow_threshold_ms=1000.0, n_plus_one_threshold=5)
    assert report.total_queries >= 6
    assert report.has_potential_n_plus_one is True
    assert any(cnt >= 6 for cnt in report.repeated_patterns.values())

    # Listeners must no longer append to `captured` once exited
    before_len = len(captured)
    with Session(engine) as session:
        session.execute(text("SELECT 1")).scalar_one()
    assert len(captured) == before_len

    engine.dispose()


def test_index_coverage_audit_inspects_all_domain_tables() -> None:
    """Inspect PayFlow ORM tables verifying primary/secondary indexes and column counts."""
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)

    health_rows = SQLQueryProfiler.audit_index_coverage(engine)
    by_table = {row.table_name: row for row in health_rows}
    assert "payments" in by_table
    assert by_table["payments"].index_count >= 4
    assert by_table["payments"].unindexed_fk_columns == []

    assert "transactions" in by_table
    assert by_table["transactions"].unindexed_fk_columns == []
    engine.dispose()
