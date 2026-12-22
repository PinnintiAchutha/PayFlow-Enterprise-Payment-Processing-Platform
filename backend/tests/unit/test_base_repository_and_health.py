"""Unit tests for BaseRepository, database helpers, and health endpoints."""

from fastapi.testclient import TestClient
from sqlalchemy import String, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import check_database_health
from app.core.exceptions import NotFoundError
from app.models.base import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.repositories.base import BaseRepository


class _IsolatedBase(DeclarativeBase):
    """Isolated declarative registry so test tables do not pollute app Base.metadata."""


class SampleItem(_IsolatedBase, UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin):
    """Temporary test model verifying mixins and BaseRepository behavior."""

    __tablename__ = "test_sample_items"

    name: Mapped[str] = mapped_column(String(80), nullable=False)


def _create_isolated_session() -> Session:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SampleItem.__table__.create(bind=engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False)()


def test_base_repository_crud_pagination_and_soft_delete() -> None:
    """BaseRepository supports create, get_or_404, pagination, and soft delete."""
    session = _create_isolated_session()
    try:
        repo = BaseRepository(session, SampleItem)
        for i in range(5):
            repo.create(SampleItem(name=f"item-{i}"))
        session.commit()

        items, total = repo.list_paginated(offset=1, limit=2)
        assert total == 5
        assert len(items) == 2

        target = items[0]
        fetched = repo.get_or_404(target.id)
        assert fetched.id == target.id

        repo.soft_delete(target)
        session.commit()
        assert repo.count() == 4
        assert repo.get_by_id(target.id) is None
        assert repo.get_by_id(target.id, include_deleted=True) is not None

        try:
            repo.get_or_404("non-existent-id")
            raise AssertionError("Expected NotFoundError")
        except NotFoundError as exc:
            assert exc.status_code == 404
    finally:
        session.close()


def test_health_and_readiness_endpoints(client: TestClient, db_session: Session) -> None:
    """Health and readiness endpoints return healthy DB status."""
    assert check_database_health(db_session) is True

    res = client.get("/api/v1/health")
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True
    assert body["data"]["status"] == "healthy"
    assert body["data"]["database"] == "connected"

    ready_res = client.get("/api/v1/ready")
    assert ready_res.status_code == 200
    assert ready_res.json()["data"]["ready"] == "true"
