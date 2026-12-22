"""Micro-benchmark harness measuring financial workflow latency and throughput."""

import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.core.cache import CacheManager, InMemoryTTLCache
from app.core.config import Settings
from app.core.constants import Currency, Environment
from app.core.money import quantize_amount
from app.payments.fx_engine import SimulatedFXRateEngine


@dataclass(frozen=True, slots=True)
class BenchmarkMetric:
    """Latency percentiles and throughput summary for a single benchmark scenario."""

    name: str
    iterations: int
    total_ms: float
    mean_ms: float
    p95_ms: float
    ops_per_second: float


class BenchmarkSuite:
    """Runs deterministic in-memory performance probes for core fintech calculations."""

    @staticmethod
    def measure(name: str, *, iterations: int, fn: Callable[[], object]) -> BenchmarkMetric:
        """Execute ``fn`` repeatedly returning latency distribution and throughput."""
        samples_ms: list[float] = []
        t0 = time.perf_counter()
        for _ in range(iterations):
            start = time.perf_counter()
            fn()
            samples_ms.append((time.perf_counter() - start) * 1000.0)
        elapsed_s = max(1e-9, time.perf_counter() - t0)
        samples_ms.sort()
        p95_idx = min(iterations - 1, int(iterations * 0.95))
        return BenchmarkMetric(
            name=name,
            iterations=iterations,
            total_ms=round(elapsed_s * 1000.0, 2),
            mean_ms=round(statistics.fmean(samples_ms), 4),
            p95_ms=round(samples_ms[p95_idx], 4),
            ops_per_second=round(iterations / elapsed_s, 1),
        )

    @classmethod
    def run_standard_suite(cls, *, iterations: int = 100) -> list[BenchmarkMetric]:
        """Run CPU benchmarks across Decimal quantization, FX quotes, and TTL cache."""
        fx = SimulatedFXRateEngine()
        cfg = Settings(
            environment=Environment.TESTING,
            database_url="sqlite:///:memory:",
            secret_key="bench-secret-key-for-payflow-suite-min-32-chars",
            cache_enabled=True,
        )
        cache = CacheManager(settings=cfg, backend=InMemoryTTLCache(max_entries=512))
        cache.set_json("bench:sample", {"status": "ok", "count": 10})

        return [
            cls.measure(
                "decimal_quantize_usd",
                iterations=iterations,
                fn=lambda: quantize_amount("12345.6789", Currency.USD),
            ),
            cls.measure(
                "fx_cross_quote_eur_jpy",
                iterations=iterations,
                fn=lambda: fx.quote_conversion(
                    amount="250.00",
                    source_currency=Currency.EUR,
                    target_currency=Currency.JPY,
                ),
            ),
            cls.measure(
                "cache_get_json_hit",
                iterations=iterations,
                fn=lambda: cache.get_json("bench:sample"),
            ),
        ]
