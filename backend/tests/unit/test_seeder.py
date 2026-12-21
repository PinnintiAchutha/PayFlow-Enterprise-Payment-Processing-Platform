"""Unit tests verifying idempotent enterprise database seeding."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.constants import Environment
from app.core.seeder import SYSTEM_LEDGER_ACCOUNTS, EnterpriseSeeder
from app.models.auth import User
from app.models.finance_compliance import LedgerAccount
from app.models.payments_wallets import Wallet
from app.models.users_merchants import Merchant


def test_enterprise_seeder_is_idempotent(db_session: Session) -> None:
    """Running seed_all multiple times populates once without duplicating records."""
    cfg = Settings(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="test-secret-key-for-payflow-suite-min-32-chars",
        bcrypt_rounds=4,
    )
    seeder = EnterpriseSeeder(db_session, settings=cfg)

    first = seeder.seed_all()
    assert first.users_created == 7
    assert first.merchants_created == 2
    assert first.wallets_created == 4
    assert first.ledger_accounts_created == len(SYSTEM_LEDGER_ACCOUNTS) * 4

    second = seeder.seed_all()
    assert second.users_created == 0
    assert second.merchants_created == 0
    assert second.wallets_created == 0
    assert second.ledger_accounts_created == 0

    assert db_session.execute(select(func.count()).select_from(User)).scalar_one() == 7
    assert db_session.execute(select(func.count()).select_from(Merchant)).scalar_one() == 2
    assert db_session.execute(select(func.count()).select_from(Wallet)).scalar_one() == 4
    assert (
        db_session.execute(select(func.count()).select_from(LedgerAccount)).scalar_one()
        == len(SYSTEM_LEDGER_ACCOUNTS) * 4
    )
