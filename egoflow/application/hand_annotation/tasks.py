"""Compatibility facade for offline callers with explicit shutdown ownership."""

from egoflow.application.hand_annotation.service import HandAnnotationTaskService


class HandAnnotationTasks(HandAnnotationTaskService):
    """Keep the original repository-only close behavior for offline callers."""

    def close(self) -> None:
        self.repository.close()
        self.requests.close()
