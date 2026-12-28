"""Task repository namespace; SQLAlchemy loads only when the repository is requested."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from egoflow.persistence.semantic_caption_tasks.repository import (
        SemanticCaptionTaskRepository as SemanticCaptionTaskRepository,
    )

__all__ = ["SemanticCaptionTaskRepository"]


def __getattr__(name: str) -> Any:
    if name == "SemanticCaptionTaskRepository":
        from egoflow.persistence.semantic_caption_tasks.repository import (
            SemanticCaptionTaskRepository,
        )

        globals()[name] = SemanticCaptionTaskRepository
        return SemanticCaptionTaskRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
