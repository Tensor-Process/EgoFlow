"""Accept and control dataset-version hand annotation tasks."""

import json
from collections.abc import Callable
from contextlib import closing

from egoflow.application.hand_annotation.coordination import hand_execution_lock, launch_lock
from egoflow.application.hand_annotation.launcher import (
    HandAnnotationWorkerStartError,
    LocalHandTaskLauncher,
)
from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.application.tasks.contracts import (
    HandMetadata,
    HandPreview,
    TaskCapacity,
    TaskCapacityView,
)
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskControlAction, TaskRun
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskCreate,
    HandAnnotationTaskError,
)
from egoflow.datasets.task_views import HandTaskResult, TaskPage, VersionOption
from egoflow.infrastructure.execution_lock import ExecutionLockBusy
from egoflow.operators.hand_pose import HandModelIdentity, HandPoseConfig
from egoflow.persistence.calibration import CalibrationRepository
from egoflow.persistence.hand_annotation_tasks import HandAnnotationTaskRepository
from egoflow.persistence.hand_model_requests import HandModelRequests


class HandAnnotationTaskService:
    def __init__(
        self,
        settings: LocalStorageConfig,
        *,
        server_instance_id: str | None = None,
        start_run: Callable[[str, str], None] | None = None,
        models: ModelManager | None = None,
        spec: ModelSpec | None = None,
    ):
        self._stopping = False
        self.settings = settings
        self.repository = HandAnnotationTaskRepository(settings)
        self.server_instance_id = server_instance_id
        self.spec = spec
        self.requests = HandModelRequests(settings)
        self.launcher = LocalHandTaskLauncher(
            settings, self.repository, models, spec, self.requests.interrupt_run, start_run
        )

    def begin_shutdown(self) -> None:
        self._stopping = True
        self.launcher.begin_shutdown()

    def close(self) -> None:
        self.begin_shutdown()
        # A timed-out local runner may still use the repositories. Allow close to be retried.
        self.launcher.close()
        try:
            self.reconcile()
        finally:
            self.repository.close()
            self.requests.close()

    def _config(self, revision: str) -> HandPoseConfig:
        if self.spec is not None and revision != self.spec.revision:
            raise HandAnnotationTaskError("MODEL_PROFILE_CHANGED", "请选择当前本地模型版本")
        return HandPoseConfig(
            deployment_revision=revision,
            local_model_identity=HandModelIdentity(
                model_revision=self.spec.revision if self.spec else revision,
                profile=json.loads(self.spec.config_json) if self.spec else {},
            ),
        )

    def metadata(self) -> HandMetadata:
        return dict(
            connection="EgoHand 本地 Worker",
            backend="local_grpc",
            deployment_revision=self.spec.revision if self.spec else "",
        )

    def _reconcile(self) -> None:
        active = self.repository.active()
        if not active:
            return
        try:
            with hand_execution_lock(self.settings, active["id"]):
                token = self.repository.run_token(active["active_run_id"])
                run = self.repository.run_info(token)
                code = (
                    "SERVER_RESTARTED"
                    if (
                        run["server_instance_id"]
                        and self.server_instance_id
                        and run["server_instance_id"] != self.server_instance_id
                    )
                    else "WORKER_INTERRUPTED"
                )
                self.requests.interrupt_run(active["id"], active["active_run_id"], code)
                self.repository.settle(
                    active["id"],
                    token,
                    code=code,
                    detail="执行器已中断，已保留处理进度",
                )
        except ExecutionLockBusy:
            pass

    def _capacity(self) -> TaskCapacityView:
        self._reconcile()
        active = self.repository.active()
        if active:
            return TaskCapacity(
                available=False,
                active_task_id=active["id"],
                max_running=1,
                reason="已有手部任务进行中",
            ).as_dict()
        try:
            with hand_execution_lock(self.settings):
                pass
        except ExecutionLockBusy:
            return TaskCapacity(
                available=False, active_task_id=None, max_running=1, reason="已有手部执行器运行中"
            ).as_dict()
        return TaskCapacity(
            available=True,
            active_task_id=None,
            max_running=1,
            reason=None,
        ).as_dict()

    def capacity(self) -> TaskCapacityView:
        try:
            with launch_lock(self.settings):
                return self._capacity()
        except ExecutionLockBusy:
            return TaskCapacity(
                available=False, active_task_id=None, max_running=1, reason="手部执行器正在切换状态"
            ).as_dict()

    def preview(self, version_id: str, snapshot_id: str | None = None) -> HandPreview:
        version, members = self.repository.snapshot(version_id, snapshot_id)
        missing = []
        with closing(CalibrationRepository(self.settings)) as cameras:
            for member in members:
                try:
                    if not member["calibration_id"]:
                        raise ValueError("CALIBRATION_MISSING")
                    camera = cameras.validate_video(
                        member["video_stream_id"], member["calibration_id"]
                    )
                    member["intrinsics_sha256"] = camera["content_sha256"]
                except ValueError:
                    missing.append(member["sample_name"])
        return dict(
            version_id=version_id,
            label=f"{version['name']}/V{version['version_no']}",
            submitted_count=len(members),
            calibrated_count=len(members) - len(missing),
            missing_calibration=missing[:100],
            selectable=not missing,
        )

    def create(self, request: HandAnnotationTaskCreate) -> HandTaskResult:
        if self._stopping:
            raise HandAnnotationTaskError("SERVER_STOPPING", "server is stopping")
        with launch_lock(self.settings):
            replay = self.repository.replay(request)
            if replay:
                return self.get(replay)
            capacity = self._capacity()
            if not capacity["available"]:
                raise HandAnnotationTaskError(
                    "HAND_TASK_BUSY", capacity["reason"] or "手部执行器不可用"
                )
            _, members = self.repository.snapshot(
                str(request.version_id), request.target.snapshot_id if request.target else None
            )
            with closing(CalibrationRepository(self.settings)) as cameras:
                for member in members:
                    if not member["calibration_id"]:
                        raise HandAnnotationTaskError(
                            "CALIBRATION_MISSING", f"样本缺少相机标定：{member['sample_name']}"
                        )
                    camera = cameras.validate_video(
                        member["video_stream_id"], member["calibration_id"]
                    )
                    member["intrinsics_sha256"] = camera["content_sha256"]
            config = self._config(request.deployment_revision)
            run = self.repository.create_run(
                request, config, members, server_instance_id=self.server_instance_id
            )
            self._launch(run)
            return self.get(run.task_id)

    def resume(self, task_id: str) -> HandTaskResult:
        if self._stopping:
            raise HandAnnotationTaskError("SERVER_STOPPING", "server is stopping")
        with launch_lock(self.settings):
            capacity = self._capacity()
            if not capacity["available"]:
                raise HandAnnotationTaskError(
                    "HAND_TASK_BUSY", capacity["reason"] or "手部执行器不可用"
                )
            run = self.repository.resume_run(task_id, server_instance_id=self.server_instance_id)
            self._launch(run)
            return self.get(run.task_id)

    def get(self, task_id: str) -> HandTaskResult:
        return self.repository.view(task_id)

    def page(self, page: int = 1, page_size: int = 10) -> TaskPage[HandTaskResult]:
        return self.repository.page(page, page_size)

    def version_options(self, input_id: str | None = None) -> list[VersionOption]:
        return self.repository.options()

    def request_action(self, task_id: str, action: TaskControlAction) -> HandTaskResult:
        self.repository.request_action(task_id, action)
        return self.get(task_id)

    def _launch(self, run: TaskRun) -> None:
        try:
            self.launcher.start(run)
        except HandAnnotationWorkerStartError:
            self.repository.settle(
                run.task_id,
                run.require_worker_token(),
                code="WORKER_START_FAILED",
                detail="手部执行器启动失败，请重启任务",
            )

    def reconcile(self) -> None:
        self.launcher.reap()
        self.requests.recover_finished_runs()
        try:
            with launch_lock(self.settings):
                self._reconcile()
        except ExecutionLockBusy:
            pass

    def shutdown(self) -> None:
        self.launcher.close()
        self.reconcile()
