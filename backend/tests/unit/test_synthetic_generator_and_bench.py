"""Unit tests for SyntheticWorkloadGenerator and BenchmarkSuite."""

from sqlalchemy.orm import Session

from app.simulation.benchmarks import BenchmarkSuite
from app.simulation.workload import SyntheticWorkloadGenerator


def test_synthetic_workload_preserves_accounting_invariants(db_session: Session) -> None:
    summary = SyntheticWorkloadGenerator(db_session, seed=42).generate(
        merchant_count=2,
        customer_count=3,
        payments_per_customer=2,
    )
    assert summary.merchants_created == 2
    assert summary.customers_created == 3
    assert summary.payments_processed == 6
    assert summary.refunds_processed == 1
    assert summary.settlements_settled >= 1
    assert summary.invariants_passed is True


def test_benchmark_suite_runs_and_reports_ops_per_second() -> None:
    metrics = BenchmarkSuite.run_standard_suite(iterations=25)
    assert len(metrics) == 3
    assert all(m.iterations == 25 and m.ops_per_second > 0 for m in metrics)
