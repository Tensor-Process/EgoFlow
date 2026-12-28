"""Run fixed caption windows and stop at durable window boundaries."""

import logging
import threading
from contextlib import AbstractContextManager, ExitStack, closing

from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.application.semantic_caption.clips import export_ready
from egoflow.application.semantic_caption.finalize import finalize
from egoflow.application.semantic_caption.local_inference import LocalCaptionInference
from egoflow.connectors.storage.local import verified_open
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun
from egoflow.datasets.task_inputs import CaptionWindow
from egoflow.persistence.model_requests import ModelRequestRepository
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository
from egoflow.persistence.semantic_caption_tasks.annotations import CaptionResults


class SemanticCaptionTaskRunner:
    """Execute one frozen caption run using a fresh set of repositories."""

    def __init__(
        self,
        settings: LocalStorageConfig,
        models: ModelManager,
        spec: ModelSpec,
        stop: threading.Event,
    ):
        self.settings, self.models, self.spec, self.stop = settings, models, spec, stop

    def run(self, task_id: str, run_id: str, reservation: AbstractContextManager[None]) -> None:
        with ExitStack() as resources:
            # The Service has already acquired this reservation. Keep ownership through
            # initialization, settlement and repository cleanup, including partial startup.
            resources.push(reservation)
            self._execute(task_id, run_id, resources)

    def _execute(self, task_id: str, run_id: str, resources: ExitStack) -> None:
        settings, models, spec, stop = self.settings, self.models, self.spec, self.stop
        repository: SemanticCaptionTaskRepository | None = None
        requests: ModelRequestRepository | None = None
        inference: LocalCaptionInference | None = None
        error: str | None = None
        try:
            repository = resources.enter_context(closing(SemanticCaptionTaskRepository(settings)))
            requests = resources.enter_context(closing(ModelRequestRepository(settings)))
            inference = LocalCaptionInference(settings, models, spec)
            run = TaskRun(task_id, run_id)
            mode = repository.get(task_id).get("result_mode")
            results = CaptionResults(repository.engine) if mode == "annotations" else None

            def finish_ready(window: CaptionWindow | None = None) -> None:
                if results is not None:
                    finalize(results, run, window.input_item_id if window else None)
                elif mode == "legacy_clips":
                    export_ready(repository, task_id, run_id)

            # Resume members already ready at startup, then revisit each completed window.
            finish_ready()
            while not stop.is_set():
                window = repository.claim_window(run)
                if window is None:
                    break
                try:
                    with verified_open(window.asset):
                        pass
                    request = window.request
                    normal, cached = inference.annotate(request)
                    repository.finish_window(window.id, run_id, normal, cached)
                except Exception as exc:
                    if getattr(exc, "code", None) == "TASK_CONTROL_REQUESTED":
                        repository.defer_window(window.id, run_id)
                        break
                    error = getattr(exc, "worker_code", None) or getattr(
                        exc, "code", "CAPTION_EXECUTION_FAILED"
                    )
                    repository.finish_window(window.id, run_id, None, error=error)
                    logging.exception(
                        "caption window failed task=%s run=%s window=%s",
                        task_id,
                        run_id,
                        window.id,
                    )
                    break
                finish_ready(window)
            if stop.is_set():
                error = "SERVER_STOPPING"
        except Exception as exc:
            error = getattr(exc, "code", "CAPTION_EXECUTION_FAILED")
            logging.exception("caption task runner failed task=%s run=%s", task_id, run_id)
        finally:
            try:
                if inference is not None:
                    try:
                        inference.close()
                    except Exception:
                        error = "MODEL_CLEANUP_FAILED"
                        logging.exception(
                            "caption model cleanup failed task=%s run=%s", task_id, run_id
                        )
                if requests is not None:
                    requests.interrupt_run(
                        task_id,
                        run_id,
                        error or "WORKER_INTERRUPTED",
                        task_type="semantic_annotation",
                    )
            finally:
                if repository is not None:
                    repository.settle(task_id, run_id, error)


def run_task(
    settings: LocalStorageConfig,
    models: ModelManager,
    spec: ModelSpec,
    task_id: str,
    run_id: str,
    stop: threading.Event,
    reservation: AbstractContextManager[None],
) -> None:
    """Compatibility entry for callers supplying an already acquired execution lock."""
    SemanticCaptionTaskRunner(settings, models, spec, stop).run(task_id, run_id, reservation)
