"""Shared pytest fixtures for PayFlow unit and integration tests."""

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.core.constants import Environment
from app.core.database import get_db
from app.main import create_app
from app.models.base import Base


@pytest.fixture(scope="function")
def test_settings() -> Settings:
    """Return isolated testing Settings."""
    return Settings(
        environment=Environment.TESTING,
        database_url="sqlite:///:memory:",
        secret_key="test-secret-key-for-payflow-suite-min-32-chars",
        bcrypt_rounds=4,
        log_format="text",
        rate_limit_enabled=False,
    )


@pytest.fixture(scope="function")
def db_session() -> Generator[Session, None, None]:
    """Yield an isolated in-memory SQLite session with all registered tables."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.fixture(scope="function")
def client(db_session: Session, test_settings: Settings) -> Generator[TestClient, None, None]:
    """Return a FastAPI TestClient wired to the isolated test DB session."""
    app = create_app(settings=test_settings)

    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_settings] = lambda: test_settings
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
