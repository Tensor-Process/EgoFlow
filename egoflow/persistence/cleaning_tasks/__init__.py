"""Task repository namespace; SQLAlchemy loads only when the repository is requested."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from egoflow.persistence.cleaning_tasks.repository import (
        CleaningTaskRepository as CleaningTaskRepository,
    )

__all__ = ["CleaningTaskRepository"]


def __getattr__(name: str) -> Any:
    if name == "CleaningTaskRepository":
        from egoflow.persistence.cleaning_tasks.repository import CleaningTaskRepository

        globals()[name] = CleaningTaskRepository
        return CleaningTaskRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
