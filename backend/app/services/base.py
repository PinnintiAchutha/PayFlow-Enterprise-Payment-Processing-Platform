"""Base service class providing logging and session coordination."""

from sqlalchemy.orm import Session

from app.core.logging import get_logger


class BaseService:
    """Shared base class for PayFlow domain services."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.logger = get_logger(f"{self.__class__.__module__}.{self.__class__.__name__}")

    def commit(self) -> None:
        """Commit the active unit of work."""
        self.session.commit()

    def rollback(self) -> None:
        """Roll back the active unit of work."""
        self.session.rollback()
