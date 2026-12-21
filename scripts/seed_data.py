"""CLI script to initialize schema tables and seed enterprise PayFlow demo data."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.database import get_engine, get_session_factory
from app.core.seeder import EnterpriseSeeder
from app.models import Base


def main() -> None:
    """Create schema tables if missing and execute idempotent seed."""
    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    session_factory = get_session_factory()
    with session_factory() as session:
        result = EnterpriseSeeder(session).seed_all()
        print(
            "Seed completed: "
            f"users={result.users_created}, "
            f"merchants={result.merchants_created}, "
            f"wallets={result.wallets_created}, "
            f"ledger_accounts={result.ledger_accounts_created}"
        )


if __name__ == "__main__":
    main()
