"""Serialize admission and execution of hand annotation tasks."""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.infrastructure.execution_lock import ExecutionLockBusy, execution_lock
from egoflow.persistence.hand_annotation_coordination import active_hand_task_id


def launch_lock(settings: LocalStorageConfig) -> AbstractContextManager[None]:
    return execution_lock(settings, resource="hand-launch")


@contextmanager
def hand_execution_lock(settings: LocalStorageConfig, task_id: str | None = None) -> Iterator[None]:
    with execution_lock(settings, resource="hand-task"):
        active = active_hand_task_id(settings)
        if active is not None and active != task_id:
            raise ExecutionLockBusy("已有手部任务进行中")
        yield
