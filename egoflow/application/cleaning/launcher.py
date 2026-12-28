"""Launch and reap the CPU cleaning subprocesses owned by this service."""

from collections.abc import Callable

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun
from egoflow.infrastructure.cleaning_process import start_cleaning_worker
from egoflow.infrastructure.managed_process import ManagedProcess, ProcessSupervisor


class CleaningTaskLauncher:
    def __init__(self, settings: LocalStorageConfig, supervisor: ProcessSupervisor | None):
        self.settings = settings
        self.supervisor = supervisor
        self.children: list[ManagedProcess] = []

    def start(self, run: TaskRun, acknowledged: Callable[[], bool]) -> None:
        child = start_cleaning_worker(
            self.settings,
            run.task_id,
            run.require_worker_token(),
            acknowledged=acknowledged,
            supervisor=self.supervisor,
        )
        if child is not None:
            self.children.append(child)

    def reap(self) -> None:
        if self.supervisor is not None:
            self.supervisor.reap()
        self.children[:] = [child for child in self.children if child.poll() is None]

    def close(self) -> None:
        for child in self.children:
            child.stop()
        self.children.clear()
