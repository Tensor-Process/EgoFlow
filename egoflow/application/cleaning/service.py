"""Accept, control, and recover dataset-version cleaning tasks."""

import time

from egoflow.application.cleaning.coordination import launch_lock, worker_active, worker_lock
from egoflow.application.cleaning.launcher import CleaningTaskLauncher
from egoflow.application.cleaning.task_runner import CleaningTaskRunner
from egoflow.application.tasks.contracts import CleaningMetadata, TaskCapacity, TaskCapacityView
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskControlAction, TaskRun
from egoflow.datasets.cleaning_task_contracts import CleaningTaskCreate, CleaningTaskError
from egoflow.datasets.task_views import CleaningTaskResult, CleaningVersionOption, TaskPage
from egoflow.infrastructure.cleaning_process import CleaningWorkerStartError
from egoflow.infrastructure.managed_process import ProcessSupervisor
from egoflow.persistence.cleaning_tasks import CleaningTaskRepository


class CleaningTaskService:
    """Web and CLI controls for cleaning from one dataset version into another."""

    def __init__(
        self,
        settings: LocalStorageConfig,
        *,
        server_instance_id: str | None = None,
        supervisor: ProcessSupervisor | None = None,
    ):
        if (server_instance_id is None) != (supervisor is None):
            raise ValueError("server identity and supervisor must be supplied together")
        self._stopping = False
        self.settings = settings
        self.server_instance_id = server_instance_id
        self.supervisor = supervisor
        self.launcher = CleaningTaskLauncher(settings, supervisor)
        self.repository = CleaningTaskRepository(settings)

    def begin_shutdown(self) -> None:
        self._stopping = True

    def metadata(self) -> CleaningMetadata:
        return {}

    def close(self) -> None:
        self.begin_shutdown()
        try:
            self.shutdown()
        finally:
            self.repository.close()

    def _reconcile(self) -> None:
        """发现遗留的 running 任务时，将它标记为已中断。

        数据库里的 ``running`` 可能是机器断电或 Worker 崩溃前留下的状态。
        只有成功拿到 Worker 锁，才能说明旧 Worker 已经不可能继续写结果；这时
        才能安全地把任务从运行中切换到暂停状态，等待用户继续执行。
        """
        # Caller holds launch coordination; a free execution lock proves the old
        # worker cannot still commit. PID and heartbeat alone are not sufficient.
        active = self.repository.active()
        if not active:
            return
        try:
            with worker_lock(self.settings):
                token = self.repository.run_token(active["active_run_id"])
                owner = self.repository.run_info(token)["server_instance_id"]
                reason = (
                    "SERVER_RESTARTED"
                    if (
                        self.server_instance_id is not None
                        and owner is not None
                        and owner != self.server_instance_id
                    )
                    else "WORKER_INTERRUPTED"
                )
                self.repository.stop(active["id"], token, reason=reason)
        except RuntimeError:
            return

    def capacity(self) -> TaskCapacityView:
        """返回当前是否可以启动新的清洗任务。

        当前实现每个数据库只允许一个清洗 Worker。此方法同时清理已经退出但
        仍显示为 running 的旧任务，因此既是状态查询，也是恢复入口的一部分。
        """
        try:
            with launch_lock(self.settings):
                self._reconcile()
                active = self.repository.active()
                occupied = bool(active) or worker_active(self.settings)
                return TaskCapacity(
                    available=not occupied,
                    active_task_id=active["id"] if active else None,
                    reason="已有清洗任务进行中" if occupied else None,
                    max_running=1,
                ).as_dict()
        except RuntimeError:
            return TaskCapacity(
                available=False, active_task_id=None, reason="清洗执行器正在切换状态", max_running=1
            ).as_dict()

    def get(self, task_id: str) -> CleaningTaskResult:
        return self.repository.view(task_id)

    def page(self, page: int = 1, page_size: int = 10) -> TaskPage[CleaningTaskResult]:
        return self.repository.page(page, page_size)

    def version_options(self, input_id: str | None = None) -> list[CleaningVersionOption]:
        return self.repository.options(input_id)

    def request_action(self, task_id: str, action: TaskControlAction) -> CleaningTaskResult:
        self.repository.request_action(task_id, action)
        return self.get(task_id)

    def create(self, request: CleaningTaskCreate) -> CleaningTaskResult:
        """登记新任务并启动 Worker；重复提交相同请求会返回原任务。

        先检查幂等键，避免用户重复点击“开始”产生两份任务；再确认没有其他
        Worker 占用清洗槽位。数据库成功固定输入样本和输出版本后，才启动
        子进程处理这些样本。
        """
        if self._stopping:
            raise CleaningTaskError("SERVER_STOPPING", "server is stopping")
        try:
            with launch_lock(self.settings, timeout=1):
                replay = self.repository.replay(request)
                if replay:
                    return self.get(replay)
                self._reconcile()
                if worker_active(self.settings):
                    raise CleaningTaskError("CLEANING_WORKER_BUSY", "已有清洗任务进行中")
                run = self.repository.create_run(
                    request, server_instance_id=self.server_instance_id
                )
                self._launch(run)
                return self.get(run.task_id)
        except RuntimeError as exc:
            raise CleaningTaskError("CLEANING_WORKER_BUSY", "清洗执行器正忙，请稍后重试") from exc

    def resume(self, task: str) -> CleaningTaskResult:
        """为暂停任务创建新的运行代次，并启动新的 Worker。

        新代次有新的 token。旧 Worker 即使晚到，也不能使用新 token 提交结果，
        从而避免“已停止的旧进程覆盖新进程结果”。
        """
        if self._stopping:
            raise CleaningTaskError("SERVER_STOPPING", "server is stopping")
        try:
            with launch_lock(self.settings, timeout=1):
                self._reconcile()
                if worker_active(self.settings):
                    raise CleaningTaskError("CLEANING_WORKER_BUSY", "已有清洗任务进行中")
                run = self.repository.resume_run(task, server_instance_id=self.server_instance_id)
                self._launch(run)
                return self.get(run.task_id)
        except RuntimeError as exc:
            raise CleaningTaskError("CLEANING_WORKER_BUSY", "清洗执行器正忙，请稍后重试") from exc

    def _launch(self, run: TaskRun) -> None:
        token = run.require_worker_token()
        try:
            self.launcher.start(
                run,
                acknowledged=lambda: self.repository.run_status(token) != "starting",
            )
        except CleaningWorkerStartError as exc:
            self.repository.stop(run.task_id, token, reason="WORKER_START_FAILED", detail=str(exc))

    def reconcile(self) -> None:
        self.launcher.reap()
        try:
            with launch_lock(self.settings):
                self._reconcile()
        except RuntimeError:
            pass

    def shutdown(self) -> None:
        self.launcher.close()
        deadline = time.monotonic() + 5
        while True:
            try:
                with launch_lock(self.settings), worker_lock(self.settings):
                    active = self.repository.active()
                    if active:
                        token = self.repository.run_token(active["active_run_id"])
                        if (
                            self.repository.run_info(token)["server_instance_id"]
                            == self.server_instance_id
                        ):
                            self.repository.stop(active["id"], token, reason="SERVER_RESTARTED")
                return
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.03)

    def work(self, task: str, token: str) -> None:
        """Run a task in the current process for callers of the original interface."""
        CleaningTaskRunner(self.settings, self.repository).run(task, token)
