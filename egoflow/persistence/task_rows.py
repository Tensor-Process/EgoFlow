"""SQL projections used for task execution and recovery, separate from public task views."""

from typing import TypedDict

from egoflow.core.tasks import TaskControlAction


class ActiveTask(TypedDict):
    id: str
    active_run_id: str
    phase: str
    requested_action: TaskControlAction | None
    config_json: str
    config_sha256: str


class CleaningExecution(ActiveTask):
    last_paused_at: str | None
    batch_id: str
    policy_version: str
    input_version_id: str
    output_version_id: str


class HandExecution(ActiveTask):
    version_id: str


class WorkerRun(TypedDict):
    id: str
    task_id: str
    worker_token: str
    worker_pid: int | None
    server_instance_id: str | None
    status: str
    started_at: str | None
    heartbeat_at: str | None
    finished_at: str | None
    error_code: str | None
    error_detail: str | None


class CleaningFailure(TypedDict):
    error_message: str | None
