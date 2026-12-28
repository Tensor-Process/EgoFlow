"""Typed JSON projections shared by task repositories and services.

IDs and timestamps here are strings, as returned by SQLite and the JSON APIs.
"""

from typing import Literal, NotRequired, TypedDict

from pydantic import JsonValue

from egoflow.core.tasks import TaskAction, TaskControlAction, TaskStatus


class Pagination(TypedDict):
    total: int
    page: int
    page_size: int


class TaskPage[T](Pagination):
    tasks: list[T]


class ItemPage[T](Pagination):
    items: list[T]


class TaskTarget(TypedDict):
    snapshot_id: str
    snapshot_no: int
    branch_id: str | None
    revision: int | None
    name: str | None


class VersionOption(TypedDict):
    targets: NotRequired[list[TaskTarget]]
    id: str
    dataset_id: str
    name: str
    version_no: int
    publication_state: Literal["draft", "building", "published", "failed", "aborted"]
    sample_count: int
    selectable: bool
    disabled_reason: str | None


class CleaningVersionOption(VersionOption):
    reserved: Literal[0, 1]


class CaptionVersionOption(CleaningVersionOption):
    next_version_no: int


class TaskSummary(TypedDict):
    id: str
    task_no: int
    status: TaskStatus
    requested_action: TaskControlAction | None
    submitted_count: int
    progress_completed_count: int
    created_at: str
    finished_at: str | None
    available_actions: list[TaskAction]


class VersionTaskSummary(TaskSummary):
    dataset_id: str
    phase: str
    started_at: str | None
    pause_reason: str | None
    last_error_code: str | None
    pending_count: int
    running_count: int
    error_count: int


class CleaningTaskResult(VersionTaskSummary):
    history: dict[str, JsonValue] | None
    schema_version: Literal["cleaning-task/1"]
    batch_id: str
    input_version_id: str
    output_version_id: str
    input_version_no: int
    output_version_no: int
    input_label_snapshot: str
    output_label_snapshot: str
    last_paused_at: str | None
    termination_reason: str | None
    accepted_count: int
    rejected_count: int


class HandTaskResult(VersionTaskSummary):
    dataset_name: str
    task_snapshot: dict[str, JsonValue] | None
    version_id: str
    version_no: int
    label_snapshot: str
    updated_at: str
    active_run_id: str | None
    error_detail: str | None
    reused_count: int
    backend: Literal["local_grpc", "legacy"]
    succeeded_count: int
    unknown_count: int


class WindowCounts(TypedDict):
    pending: int
    running: int
    succeeded: int
    failed: int


class CaptionTaskResult(TaskSummary):
    history: NotRequired[dict[str, JsonValue] | None]
    idempotency_key: str
    definition_sha256: str
    model_revision: str
    active_run_id: str | None
    total: int
    started_at: str
    error_code: str | None
    definition: dict[str, JsonValue]
    counts: WindowCounts
    progress: float
    result_kind: Literal["semantic_candidates", "annotations"]
    result_mode: NotRequired[Literal["annotations", "legacy_clips"]]
    candidate_segment_count: NotRequired[int]
    incomplete_sample_count: NotRequired[int]
    gap_count: NotRequired[int]
    needs_review_count: NotRequired[int]
    skipped_layer_sample_count: NotRequired[int]
    language: Literal["en", "zh-CN"]
    input_label: str
    output_label: str
    clip_count: int
    # Legacy batch tasks have no dataset version.
    task_id: NotRequired[str]
    input_version_id: NotRequired[str]
    output_version_id: NotRequired[str]
    dataset_id: NotRequired[str]
    input_version_no: NotRequired[int]
    output_version_no: NotRequired[int]
    phase: NotRequired[str | None]
    publication_state: NotRequired[str]


class CaptionClip(TypedDict):
    id: str
    task_id: str
    input_item_id: str
    output_item_id: str
    source_revision_id: str
    recording_id: str
    video_stream_id: str
    video_asset_id: str
    sample_name: str
    start_us: int
    end_us: int
    description: str
    needs_review: bool
    output_version_id: str
    video_url: str
    thumbnail_url: str
    duration_us: int
    provenance: dict[str, JsonValue]


class CaptionWindowResult(TypedDict):
    id: str
    task_id: str
    position: int
    run_id: str | None
    status: Literal["pending", "running", "succeeded", "failed"]
    normalization_id: str | None
    error_code: str | None
    cached: Literal[0, 1]
    generation_id: str | None
    input: dict[str, JsonValue]
    source: dict[str, JsonValue]
    result: dict[str, JsonValue] | None


class CaptionResults(TypedDict):
    items: list[CaptionWindowResult]
    offset: int
    limit: int
    result_kind: Literal["semantic_candidates"]
    time_axis: Literal["video_first_valid_pts"]
    recording_time_mapping: Literal["not_applied"]
    cross_window_merge: Literal["not_applied"]
