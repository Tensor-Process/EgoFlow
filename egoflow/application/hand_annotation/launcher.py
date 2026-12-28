"""Own local hand runner threads and their model leases."""

import logging
import threading
import time
from collections.abc import Callable
from contextlib import closing

from egoflow.application.hand_annotation.local_inference import LocalHandPoseInference
from egoflow.application.hand_annotation.task_runner import HandAnnotationTaskRunner
from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun
from egoflow.persistence.hand_annotation_tasks import HandAnnotationTaskRepository


class HandAnnotationWorkerStartError(RuntimeError):
    """The local runner failed to acknowledge task ownership."""


class LocalHandTaskLauncher:
    def __init__(
        self,
        settings: LocalStorageConfig,
        repository: HandAnnotationTaskRepository,
        models: ModelManager | None,
        spec: ModelSpec | None,
        interrupt_run: Callable[[str, str, str], None],
        start_run: Callable[[str, str], None] | None = None,
    ):
        self.settings, self.repository, self.models, self.spec = settings, repository, models, spec
        self.interrupt_run = interrupt_run
        self.start_run = start_run
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def start(self, run: TaskRun) -> None:
        token = run.require_worker_token()
        if self._stop.is_set():
            raise HandAnnotationWorkerStartError("server is stopping")
        if self.start_run is not None:
            self.start_run(run.task_id, token)
            return
        if self.models is None:
            raise HandAnnotationWorkerStartError("local model manager is unavailable")
        thread = threading.Thread(
            target=self._run, args=(run,), daemon=True, name=f"egoflow-hand-{run.task_id}"
        )
        try:
            thread.start()
        except Exception as exc:
            raise HandAnnotationWorkerStartError("local hand runner could not start") from exc
        self._threads.append(thread)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if self.repository.run_status(token) != "starting":
                return
            if not thread.is_alive():
                break
            time.sleep(0.01)
        raise HandAnnotationWorkerStartError("local hand runner did not acknowledge startup")

    def _run(self, run: TaskRun) -> None:
        models = self.models
        assert models is not None
        task_id, token = run.task_id, run.require_worker_token()
        with closing(HandAnnotationTaskRepository(self.settings)) as repository:
            try:
                runner = HandAnnotationTaskRunner(
                    self.settings,
                    repository,
                    open_inference=lambda task, run_id: closing(
                        LocalHandPoseInference(self.settings, models, self.spec, task, run_id)
                    ),
                    should_stop=self._stop.is_set,
                )
                runner.run(task_id, token)
            except Exception:
                logging.exception("local hand task runner failed: %s", task_id)
            finally:
                self.interrupt_run(
                    task_id,
                    run.run_id,
                    "SERVER_RESTARTED" if self._stop.is_set() else "WORKER_INTERRUPTED",
                )

    def reap(self) -> None:
        self._threads[:] = [thread for thread in self._threads if thread.is_alive()]

    def begin_shutdown(self) -> None:
        self._stop.set()

    def close(self) -> None:
        self.begin_shutdown()
        for thread in self._threads:
            thread.join(timeout=30)
            if thread.is_alive():
                raise RuntimeError("hand runner did not stop after model termination")
