"""Public HandAnnotationTaskRepository facade for task storage operations."""

from typing import Any, Unpack

from sqlalchemy import Connection

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun
from egoflow.datasets.contracts import Asset
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskCreate,
)
from egoflow.datasets.task_inputs import HandAnnotationInput, HandInputUpdate
from egoflow.datasets.task_views import HandTaskResult, TaskPage, VersionOption
from egoflow.operators.hand_pose import HandPoseConfig
from egoflow.persistence.hand_annotation_tasks import (
    admission,
    execution,
    ownership,
    queries,
    settlement,
)
from egoflow.persistence.sqlite import metadata_engine, require_current_schema
from egoflow.persistence.task_rows import HandExecution, WorkerRun


class HandAnnotationTaskRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)
        with self.engine.connect() as c:
            require_current_schema(c)

    def close(self) -> None:
        self.engine.dispose()

    def fenced(self, c: Connection, task_id: str, token: str) -> HandExecution:
        return ownership.fenced(self.engine, c, task_id, token)

    def options(self) -> list[VersionOption]:
        return queries.options(self.engine)

    def snapshot(
        self, version_id: str, snapshot_id: str | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return queries.snapshot(self.engine, version_id, snapshot_id)

    def replay(self, request: HandAnnotationTaskCreate) -> str | None:
        return admission.replay(self.engine, request)

    def create(
        self,
        request: HandAnnotationTaskCreate,
        config: HandPoseConfig,
        members: list[dict[str, Any]],
        *,
        server_instance_id: str | None = None,
    ) -> tuple[str, str]:
        run = admission.create(
            self.engine, request, config, members, server_instance_id=server_instance_id
        )
        return (run.task_id, run.require_worker_token())

    def create_run(
        self,
        request: HandAnnotationTaskCreate,
        config: HandPoseConfig,
        members: list[dict[str, Any]],
        *,
        server_instance_id: str | None = None,
    ) -> TaskRun:
        return admission.create(
            self.engine, request, config, members, server_instance_id=server_instance_id
        )

    def view(self, task_id: str) -> HandTaskResult:
        return queries.view(self.engine, task_id)

    def page(self, page: int = 1, page_size: int = 10) -> TaskPage[HandTaskResult]:
        return queries.page(self.engine, page, page_size)

    def active(self) -> HandExecution | None:
        return queries.active(self.engine)

    def run_token(self, run_id: str) -> str:
        return execution.run_token(self.engine, run_id)

    def run_status(self, token: str) -> str:
        return execution.run_status(self.engine, token)

    def run_info(self, token: str) -> WorkerRun:
        return execution.run_info(self.engine, token)

    def execution(self, task_id: str, token: str) -> HandExecution:
        return execution.execution(self.engine, task_id, token)

    def asset(self, asset_id: str) -> Asset:
        return execution.asset(self.engine, asset_id)

    def register_timeline(self, asset: Asset) -> None:
        return execution.register_timeline(self.engine, asset)

    def resume(self, task_id: str, *, server_instance_id: str | None = None) -> str:
        run = admission.resume(self.engine, task_id, server_instance_id=server_instance_id)
        return run.require_worker_token()

    def resume_run(self, task_id: str, *, server_instance_id: str | None = None) -> TaskRun:
        return admission.resume(self.engine, task_id, server_instance_id=server_instance_id)

    def request_action(self, task_id: str, action: str) -> None:
        return settlement.request_action(self.engine, task_id, action)

    def acknowledge(self, task_id: str, token: str, pid: int) -> None:
        return execution.acknowledge(self.engine, task_id, token, pid)

    def checked(self, task_id: str, token: str, health: dict[str, Any]) -> None:
        return execution.checked(self.engine, task_id, token, health)

    def next_input(self, task_id: str, token: str) -> HandAnnotationInput | None:
        return execution.next_input(self.engine, task_id, token)

    def update_input(
        self, task_id: str, token: str, input_id: str, **values: Unpack[HandInputUpdate]
    ) -> None:
        return execution.update_input(self.engine, task_id, token, input_id, **values)

    def settle(
        self, task_id: str, token: str, *, code: str | None = None, detail: str | None = None
    ) -> None:
        return settlement.settle(self.engine, task_id, token, code=code, detail=detail)
