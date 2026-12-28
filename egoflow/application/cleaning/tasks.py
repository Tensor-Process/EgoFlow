"""Compatibility facade for offline callers with explicit shutdown ownership."""

from egoflow.application.cleaning.service import CleaningTaskService


class CleaningTasks(CleaningTaskService):
    """Keep the original repository-only close behavior for offline callers."""

    def close(self) -> None:
        self.repository.close()
