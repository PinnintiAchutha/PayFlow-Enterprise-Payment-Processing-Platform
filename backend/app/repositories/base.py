"""Generic repository abstraction for SQLAlchemy models."""

from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import NotFoundError
from app.models.base import Base


class BaseRepository[ModelT: Base]:
    """Reusable CRUD and pagination repository for SQLAlchemy entities."""

    def __init__(self, session: Session, model: type[ModelT]) -> None:
        self.session = session
        self.model = model

    def _base_query(self, *, include_deleted: bool = False) -> Select[tuple[ModelT]]:
        stmt = select(self.model)
        if not include_deleted and hasattr(self.model, "is_deleted"):
            stmt = stmt.where(self.model.is_deleted.is_(False))  # type: ignore[attr-defined]
        return stmt

    def get_by_id(self, entity_id: str, *, include_deleted: bool = False) -> ModelT | None:
        """Fetch an entity by primary key ID or return None."""
        stmt = self._base_query(include_deleted=include_deleted).where(
            self.model.id == entity_id  # type: ignore[attr-defined]
        )
        return self.session.execute(stmt).scalar_one_or_none()

    def get_or_404(self, entity_id: str, *, resource_name: str | None = None) -> ModelT:
        """Fetch an entity by ID or raise NotFoundError."""
        entity = self.get_by_id(entity_id)
        if entity is None:
            label = resource_name or self.model.__name__
            raise NotFoundError(
                f"{label} not found.",
                details={"id": entity_id, "resource": label},
            )
        return entity

    def create(self, entity: ModelT, *, flush: bool = True) -> ModelT:
        """Persist a new entity instance."""
        self.session.add(entity)
        if flush:
            self.session.flush()
            self.session.refresh(entity)
        return entity

    def save(self, entity: ModelT, *, flush: bool = True) -> ModelT:
        """Attach/flush changes to an existing entity."""
        self.session.add(entity)
        if flush:
            self.session.flush()
            self.session.refresh(entity)
        return entity

    def count(self, *, filters: list[Any] | None = None, include_deleted: bool = False) -> int:
        """Count matching records."""
        stmt = select(func.count()).select_from(self.model)
        if not include_deleted and hasattr(self.model, "is_deleted"):
            stmt = stmt.where(self.model.is_deleted.is_(False))  # type: ignore[attr-defined]
        if filters:
            for condition in filters:
                stmt = stmt.where(condition)
        return int(self.session.execute(stmt).scalar_one())

    def list_paginated(
        self,
        *,
        offset: int = 0,
        limit: int = 20,
        filters: list[Any] | None = None,
        order_by: Any | None = None,
        include_deleted: bool = False,
    ) -> tuple[list[ModelT], int]:
        """Return a tuple of ``(items, total_count)`` using offset/limit pagination."""
        stmt = self._base_query(include_deleted=include_deleted)
        if filters:
            for condition in filters:
                stmt = stmt.where(condition)
        if order_by is not None:
            stmt = stmt.order_by(order_by)
        elif hasattr(self.model, "created_at"):
            stmt = stmt.order_by(self.model.created_at.desc())  # type: ignore[attr-defined]

        total = self.count(filters=filters, include_deleted=include_deleted)
        items = list(self.session.execute(stmt.offset(offset).limit(limit)).scalars().all())
        return items, total

    def soft_delete(self, entity: ModelT) -> ModelT:
        """Soft-delete an entity when supported, or delete physically otherwise."""
        if hasattr(entity, "mark_deleted"):
            entity.mark_deleted()  # type: ignore[attr-defined]
            return self.save(entity)
        self.session.delete(entity)
        self.session.flush()
        return entity
