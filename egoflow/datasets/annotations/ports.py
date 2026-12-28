"""Application boundary. Implementations own their read and write transactions."""

from typing import Protocol

from egoflow.datasets.annotations.model import (
    AnnotationState,
    EditPlan,
    PreviewSource,
    SaveEdits,
    SaveResult,
)


class AnnotationStore(Protocol):
    def preview(
        self, dataset: str, snapshot: str, item: str, candidate_task_id: str | None = None
    ) -> PreviewSource: ...
    def load_for_edit(self, dataset: str, snapshot: str, item: str) -> AnnotationState: ...
    def commit(
        self, dataset: str, command: SaveEdits, base: AnnotationState, plan: EditPlan
    ) -> SaveResult: ...
