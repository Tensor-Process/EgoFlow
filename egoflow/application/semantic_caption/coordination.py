"""Caption admission and execution use the existing cross-process lock domains."""

from contextlib import AbstractContextManager

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.infrastructure.execution_lock import execution_lock


def launch_lock(settings: LocalStorageConfig) -> AbstractContextManager[None]:
    return execution_lock(settings, resource="semantic-caption-start")


def worker_lock(
    settings: LocalStorageConfig, task_id: str | None = None
) -> AbstractContextManager[None]:
    return execution_lock(settings, resource="semantic-caption", job_id=task_id)
