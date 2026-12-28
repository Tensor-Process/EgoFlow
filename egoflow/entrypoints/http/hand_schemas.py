"""Persisted hand task projections and creation options."""

from typing import Literal
from uuid import UUID

from pydantic import StrictBool

from egoflow.core.contracts import Contract, Count, Positive
from egoflow.core.tasks import TaskAction, TaskControlAction, TaskStatus
from egoflow.datasets.preview_contracts import TaskSnapshot
from egoflow.entrypoints.http.schemas import CleaningCapacity
from egoflow.entrypoints.http.version_schemas import TaskTarget


class VersionOption(Contract):
    targets: list[TaskTarget] | None = None
    id: UUID
    dataset_id: UUID
    name: str
    version_no: Positive
    publication_state: Literal["draft", "building", "published", "failed", "aborted"]
    sample_count: Count
    selectable: StrictBool
    disabled_reason: str | None


class HandOptions(Contract):
    versions: list[VersionOption]
    connection: str
    backend: Literal["local_grpc"]
    deployment_revision: str


class HandPreview(Contract):
    version_id: UUID
    label: str
    submitted_count: Positive
    calibrated_count: Count
    missing_calibration: list[str]
    selectable: StrictBool


class HandTask(Contract):
    dataset_name: str
    task_snapshot: TaskSnapshot | None
    id: UUID
    task_no: Positive
    version_id: UUID
    label_snapshot: str
    status: TaskStatus
    phase: str
    requested_action: TaskControlAction | None
    submitted_count: Positive
    active_run_id: UUID | None
    created_at: str
    started_at: str | None
    finished_at: str | None
    updated_at: str
    pause_reason: str | None
    last_error_code: str | None
    error_detail: str | None
    dataset_id: UUID
    version_no: Positive
    reused_count: Count
    backend: Literal["local_grpc", "legacy"]
    pending_count: Count
    running_count: Count
    succeeded_count: Count
    error_count: Count
    unknown_count: Count
    progress_completed_count: Count
    available_actions: list[TaskAction]


class HandTaskPage(Contract):
    tasks: list[HandTask]
    total: Count
    page: Positive
    page_size: Literal[10, 20, 50]
    capacity: CleaningCapacity
