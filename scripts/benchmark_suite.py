"""CLI script running PayFlow core latency and throughput benchmarks."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.simulation.benchmarks import BenchmarkSuite  # noqa: E402


def main() -> int:
    """Execute standard CPU/cache benchmarks and print JSON metrics."""
    results = BenchmarkSuite.run_standard_suite(iterations=200)
    print(json.dumps([asdict(r) for r in results], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
