"""Own caption runner threads and their shutdown signal."""

import threading
from contextlib import AbstractContextManager

from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.application.semantic_caption.task_runner import SemanticCaptionTaskRunner
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun


class SemanticCaptionTaskLauncher:
    def __init__(self, settings: LocalStorageConfig, models: ModelManager, spec: ModelSpec | None):
        self.settings, self.models, self.spec = settings, models, spec
        self.stop = threading.Event()
        self.threads: list[threading.Thread] = []

    def start(self, run: TaskRun, reservation: AbstractContextManager[None]) -> None:
        task_id, run_id = run.task_id, run.run_id
        assert self.spec is not None
        runner = SemanticCaptionTaskRunner(self.settings, self.models, self.spec, self.stop)
        thread = threading.Thread(
            target=runner.run,
            args=(task_id, run_id, reservation),
            name=f"caption-{task_id}",
            daemon=True,
        )
        thread.start()
        self.reap()
        self.threads.append(thread)

    def reap(self) -> None:
        self.threads[:] = [thread for thread in self.threads if thread.is_alive()]

    def await_cleanup(self) -> None:
        for thread in self.threads:
            thread.join(timeout=5)

    def begin_shutdown(self) -> None:
        self.stop.set()

    def close(self) -> None:
        self.begin_shutdown()
        for thread in self.threads:
            thread.join(timeout=30)
            if thread.is_alive():
                raise RuntimeError("caption runner did not stop after model termination")
