"""SQLAlchemy engine, session management, and transaction helpers."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)


def build_engine(settings: Settings | None = None) -> Engine:
    """Create a configured SQLAlchemy Engine for SQLite or PostgreSQL."""
    cfg = settings or get_settings()
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {
        "echo": cfg.db_echo,
        "future": True,
    }

    if cfg.is_sqlite:
        connect_args["check_same_thread"] = False
        engine_kwargs["connect_args"] = connect_args
    else:
        engine_kwargs["pool_size"] = cfg.db_pool_size
        engine_kwargs["max_overflow"] = cfg.db_max_overflow
        engine_kwargs["pool_pre_ping"] = True

    engine = create_engine(cfg.database_url, **engine_kwargs)

    if cfg.is_sqlite:

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

    return engine


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    """Return the singleton database engine, creating it on first access."""
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return the singleton sessionmaker bound to the active engine."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_database_globals() -> None:
    """Reset cached engine and session factory (used in tests or reconfiguration)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a scoped SQLAlchemy Session."""
    factory = get_session_factory()
    db = factory()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def transaction_scope(session: Session) -> Generator[Session, None, None]:
    """Context manager committing on success and rolling back on error."""
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise


def check_database_health(session: Session) -> bool:
    """Execute a lightweight SELECT 1 probe against the configured database."""
    try:
        session.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.error("Database health check failed: %s", exc)
        return False
