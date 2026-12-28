"""Task repository namespace; SQLAlchemy loads only when the repository is requested."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from egoflow.persistence.hand_annotation_tasks.repository import (
        HandAnnotationTaskRepository as HandAnnotationTaskRepository,
    )

__all__ = ["HandAnnotationTaskRepository"]


def __getattr__(name: str) -> Any:
    if name == "HandAnnotationTaskRepository":
        from egoflow.persistence.hand_annotation_tasks.repository import (
            HandAnnotationTaskRepository,
        )

        globals()[name] = HandAnnotationTaskRepository
        return HandAnnotationTaskRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
