"""Server-owned semantic caption tasks; GPU work stays in the registered model worker."""

from contextlib import AbstractContextManager
from typing import Literal
from uuid import uuid4

from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.application.semantic_caption.coordination import launch_lock, worker_lock
from egoflow.application.semantic_caption.launcher import SemanticCaptionTaskLauncher
from egoflow.application.semantic_caption.planner import prepare_plan
from egoflow.application.tasks.contracts import CaptionMetadata, TaskCapacity, TaskCapacityView
from egoflow.core.captioning import CaptionWorkerConfig
from egoflow.core.errors import JobError
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskControlAction, TaskRun
from egoflow.datasets.annotations.assembly import POLICY
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionTaskCreate
from egoflow.datasets.task_views import CaptionTaskResult, CaptionVersionOption, ItemPage
from egoflow.infrastructure.execution_lock import ExecutionLockBusy
from egoflow.persistence.model_requests import ModelRequestRepository
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository


class CaptionTaskDetail(CaptionTaskResult):
    progress_unit: Literal["samples", "windows"]
    cross_window_merge: Literal["temporal-partition/1", "not_applied", "overlap-midpoint/2"]


class CaptionTaskPage(ItemPage[CaptionTaskResult]):
    capacity: TaskCapacityView


class SemanticCaptionTaskService:
    def __init__(self, settings: LocalStorageConfig, models: ModelManager, spec: ModelSpec | None):
        self.settings, self.models, self.spec = settings, models, spec
        self.repository = SemanticCaptionTaskRepository(settings)
        self.requests = ModelRequestRepository(settings)
        self.launcher = SemanticCaptionTaskLauncher(settings, models, spec)

    def _profile(self, revision: str) -> CaptionWorkerConfig:
        if self.spec is None:
            raise JobError("MODEL_NOT_CONFIGURED", "请配置 models/egocaptioner/runtime.json")
        if revision != self.spec.revision:
            raise JobError("MODEL_PROFILE_CHANGED", "模型配置变化，请创建新任务")
        return CaptionWorkerConfig.model_validate_json(self.spec.config_json)

    def create(self, request: SemanticCaptionTaskCreate) -> CaptionTaskDetail:
        if self.launcher.stop.is_set():
            raise JobError("SERVER_STOPPING", "server is stopping")
        profile = self._profile(request.model_revision)
        # A retry must reproduce the frozen plan, including pre-overview window boundaries.
        prior = self.repository.prior_plan(request.idempotency_key) if request.target else None
        if (
            "result_mode" not in request.model_fields_set
            and request.target is not None
            and request.layers == ("segments",)
            and prior is not None
            and prior[0] == "legacy_clips"
        ):
            request = request.model_copy(update={"result_mode": "legacy_clips"})
        identifier = str(uuid4())
        definition, windows = prepare_plan(
            self.settings,
            self.repository,
            request,
            profile,
            identifier,
            original_planner=prior is not None and prior[1] == "caption.windows/1",
        )
        if existing := self.repository.existing(request.idempotency_key, definition):
            return self.get(existing)
        self._await_cleanup()
        with launch_lock(self.settings):
            reservation = worker_lock(self.settings, identifier)
            reservation.__enter__()
            try:
                self._recover()
                if existing := self.repository.existing(request.idempotency_key, definition):
                    reservation.__exit__(None, None, None)
                    return self.get(existing)
                run = self.repository.create_run(
                    identifier, definition, self.models.server_instance_id, windows
                )
                self._launch(run, reservation)
            except BaseException:
                reservation.__exit__(None, None, None)
                raise
        return self.get(identifier)

    def _launch(self, run: TaskRun, reservation: AbstractContextManager[None]) -> None:
        try:
            self.launcher.start(run, reservation)
        except BaseException:
            self.repository.settle(run.task_id, run.run_id, "WORKER_START_FAILED")
            raise

    def resume(self, task_id: str) -> CaptionTaskDetail:
        if self.launcher.stop.is_set():
            raise JobError("SERVER_STOPPING", "server is stopping")
        self._profile(self.get(task_id)["model_revision"])
        self._await_cleanup()
        with launch_lock(self.settings):
            reservation = worker_lock(self.settings, task_id)
            reservation.__enter__()
            try:
                self._recover()
                run = self.repository.resume_run(task_id, self.models.server_instance_id)
                self._launch(run, reservation)
            except BaseException:
                reservation.__exit__(None, None, None)
                raise
        return self.get(task_id)

    def _await_cleanup(self) -> None:
        if self.repository.active() is None:
            self.launcher.await_cleanup()

    def request_action(self, task_id: str, action: TaskControlAction) -> CaptionTaskDetail:
        self.repository.request_action(task_id, action)
        return self.get(task_id)

    def get(self, task_id: str) -> CaptionTaskDetail:
        result = self.repository.get(task_id)
        dataset = bool(result.get("input_version_id"))
        mode = result.get("result_mode")
        return {
            **result,
            "progress_unit": "samples" if dataset else "windows",
            "cross_window_merge": POLICY
            if mode == "annotations"
            else ("temporal-partition/1" if dataset else "not_applied"),
        }

    def page(self, page: int = 1, page_size: int = 10) -> CaptionTaskPage:
        return {**self.repository.page(page, page_size), "capacity": self.capacity()}

    def capacity(self) -> TaskCapacityView:
        active = self.repository.active()
        result = TaskCapacity(
            available=active is None and self.spec is not None,
            active_task_id=active["id"] if active else None,
            reason="模型未配置" if self.spec is None else "已有语义任务进行中" if active else None,
        ).as_dict()
        result["model_revision"] = self.spec.revision if self.spec else None
        return result

    def metadata(self) -> CaptionMetadata:
        return {
            "model_id": "egocaptioner",
            "default_language": "en",
            "languages": [
                {"value": "en", "label": "English"},
                {"value": "zh-CN", "label": "简体中文"},
            ],
        }

    def version_options(self, input_id: str | None = None) -> list[CaptionVersionOption]:
        return self.repository.version_options()

    def _recover(self) -> None:
        active = self.repository.active()
        if active:
            if active["active_run_id"] is None:
                raise JobError("TASK_STATE_INVALID", "active caption task has no run")
            self.requests.interrupt_run(
                active["id"],
                active["active_run_id"],
                "WORKER_INTERRUPTED",
                task_type="semantic_annotation",
            )
            self.repository.settle(active["id"], active["active_run_id"], "WORKER_INTERRUPTED")

    def reconcile(self) -> None:
        try:
            with (
                launch_lock(self.settings),
                worker_lock(self.settings),
            ):
                self._recover()
        except ExecutionLockBusy:
            pass

    def begin_shutdown(self) -> None:
        self.launcher.begin_shutdown()

    def close(self) -> None:
        self.launcher.close()
        self.repository.close()
        self.requests.close()
