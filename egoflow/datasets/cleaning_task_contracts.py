"""Version-based cleaning requests and progress; no execution or storage dependencies."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from egoflow.core.contracts import Contract, Count, NonEmpty, Positive
from egoflow.core.tasks import TaskAction, TaskControlAction, TaskStatus
from egoflow.datasets.versioning.contracts import BranchCreate, Target, TaskHistory


class CleaningTaskError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class CleaningOutput(Contract):
    mode: Literal["new", "existing"]
    version_id: UUID | None = None

    @model_validator(mode="after")
    def target(self) -> Self:
        if (self.mode == "existing") != (self.version_id is not None):
            raise ValueError("existing output requires version_id; new output cannot specify it")
        return self


class CleaningTaskCreate(Contract):
    target: Target | BranchCreate | None = None
    input_version_id: UUID
    output: CleaningOutput
    idempotency_key: str = Field(min_length=8, max_length=128)


class CleaningTaskProgress(Contract):
    submitted_count: Positive
    accepted_count: Count
    rejected_count: Count
    error_count: Count
    pending_count: Count
    running_count: Count
    progress_completed_count: Count

    @model_validator(mode="after")
    def partition(self) -> Self:
        if self.progress_completed_count != self.accepted_count + self.rejected_count:
            raise ValueError("progress counts only valid decisions")
        if self.submitted_count != sum(
            (
                self.progress_completed_count,
                self.error_count,
                self.pending_count,
                self.running_count,
            )
        ):
            raise ValueError("task counts must partition submitted samples")
        return self


class CleaningTaskView(CleaningTaskProgress):
    history: TaskHistory | None = None
    schema_version: Literal["cleaning-task/1"] = "cleaning-task/1"
    id: UUID
    task_no: Positive
    batch_id: UUID
    input_version_id: UUID
    output_version_id: UUID
    dataset_id: UUID
    input_version_no: Positive
    output_version_no: Positive
    input_label_snapshot: NonEmpty
    output_label_snapshot: NonEmpty
    status: TaskStatus
    phase: str
    requested_action: TaskControlAction | None
    created_at: str
    started_at: str | None
    finished_at: str | None
    last_paused_at: str | None
    pause_reason: str | None
    termination_reason: str | None
    last_error_code: str | None
    available_actions: tuple[TaskAction, ...]
