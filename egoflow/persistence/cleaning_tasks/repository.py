"""Public CleaningTaskRepository facade for task storage operations."""

from typing import Unpack

from sqlalchemy import Connection

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun
from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskCreate,
)
from egoflow.datasets.task_inputs import CleaningCheckpoint, CleaningTaskInput
from egoflow.datasets.task_views import CleaningTaskResult, CleaningVersionOption, TaskPage
from egoflow.operators.cleaning import CleaningDecision
from egoflow.persistence.cleaning_tasks import admission, execution, ownership, queries, settlement
from egoflow.persistence.sqlite import metadata_engine, require_current_schema
from egoflow.persistence.task_rows import CleaningExecution, CleaningFailure, WorkerRun


class CleaningTaskRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)
        with self.engine.connect() as c:
            require_current_schema(c)

    def close(self) -> None:
        self.engine.dispose()

    @staticmethod
    def writer(c: Connection) -> None:
        return ownership.writer(c)

    def options(self, input_id: str | None = None) -> list[CleaningVersionOption]:
        return queries.options(self.engine, input_id)

    def active(self) -> CleaningExecution | None:
        return queries.active(self.engine)

    def run_token(self, run_id: str) -> str:
        return execution.run_token(self.engine, run_id)

    def run_status(self, token: str) -> str:
        return execution.run_status(self.engine, token)

    def replay(self, request: CleaningTaskCreate) -> str | None:
        return admission.replay(self.engine, request)

    def create(
        self, request: CleaningTaskCreate, *, server_instance_id: str | None = None
    ) -> tuple[str, str]:
        run = admission.create(self.engine, request, server_instance_id=server_instance_id)
        return (run.task_id, run.require_worker_token())

    def create_run(
        self, request: CleaningTaskCreate, *, server_instance_id: str | None = None
    ) -> TaskRun:
        return admission.create(self.engine, request, server_instance_id=server_instance_id)

    def resume(self, task: str, *, server_instance_id: str | None = None) -> str:
        run = admission.resume(self.engine, task, server_instance_id=server_instance_id)
        return run.require_worker_token()

    def resume_run(self, task: str, *, server_instance_id: str | None = None) -> TaskRun:
        return admission.resume(self.engine, task, server_instance_id=server_instance_id)

    def run_info(self, token: str) -> WorkerRun:
        return execution.run_info(self.engine, token)

    def request_action(self, task: str, action: str) -> None:
        return settlement.request_action(self.engine, task, action)

    @staticmethod
    def fenced(c: Connection, task: str, token: str) -> CleaningExecution:
        return ownership.fenced(c, task, token)

    def acknowledge(self, task: str, token: str, pid: int) -> None:
        return execution.acknowledge(self.engine, task, token, pid)

    def next_input(self, task: str, token: str) -> CleaningTaskInput | None:
        return execution.next_input(self.engine, task, token)

    def item_update(
        self, task: str, token: str, item: str, **values: Unpack[CleaningCheckpoint]
    ) -> None:
        return execution.item_update(self.engine, task, token, item, **values)

    def finish_item(
        self, task: str, token: str, item: str, decision: CleaningDecision, elapsed: float
    ) -> None:
        return execution.finish_item(self.engine, task, token, item, decision, elapsed)

    def stop(
        self, task: str, token: str, *, reason: str | None = None, detail: str | None = None
    ) -> None:
        return settlement.stop(self.engine, task, token, reason=reason, detail=detail)

    def publish(self, task: str, token: str) -> bool:
        return settlement.publish(self.engine, task, token)

    def execution(self, task: str, token: str) -> CleaningExecution:
        return execution.execution(self.engine, task, token)

    def item_failure(self, item_id: str) -> CleaningFailure | None:
        return queries.item_failure(self.engine, item_id)

    def view(self, task: str) -> CleaningTaskResult:
        return queries.view(self.engine, task)

    def page(self, page: int = 1, page_size: int = 10) -> TaskPage[CleaningTaskResult]:
        return queries.page(self.engine, page, page_size)
