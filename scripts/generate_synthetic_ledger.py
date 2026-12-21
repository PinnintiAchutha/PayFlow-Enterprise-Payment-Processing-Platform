"""CLI script to generate reproducible synthetic PayFlow ledger & settlement activity."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.database import get_session_factory  # noqa: E402
from app.simulation.workload import SyntheticWorkloadGenerator  # noqa: E402


def main() -> int:
    """Populate synthetic transactions and print JSON verification summary."""
    session = get_session_factory()()
    try:
        summary = SyntheticWorkloadGenerator(session).generate()
        print(json.dumps(asdict(summary), indent=2))
        return 0 if summary.invariants_passed else 1
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
