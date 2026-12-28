"""Caption task, window and derived-clip HTTP projections."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, JsonValue, StrictBool

from egoflow.core.captioning import CaptionNormalization, CaptionWindowParameters
from egoflow.core.captioning import CaptionTask as InferenceTask
from egoflow.core.contracts import Contract, Count, Positive
from egoflow.core.tasks import TaskAction, TaskControlAction, TaskStatus
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionParameters
from egoflow.datasets.versioning.contracts import TaskHistory
from egoflow.entrypoints.http.schemas import CleaningCapacity, CleaningVersionOption


class CaptionCapacity(CleaningCapacity):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "available": False,
                    "active_task_id": None,
                    "reason": "模型未配置",
                    "max_running": 1,
                    "model_revision": None,
                }
            ]
        }
    )

    model_revision: str | None


class CaptionVersionOption(CleaningVersionOption):
    next_version_no: Positive


class CaptionLanguageOption(Contract):
    value: Literal["en", "zh-CN"]
    label: str


class CaptionOptions(CaptionCapacity):
    versions: list[CaptionVersionOption]
    model_id: str
    default_language: Literal["en", "zh-CN"]
    languages: list[CaptionLanguageOption]


# Previously stored tasks and window evidence remain readable, including retired modes.
class RecordedCaptionMode(Contract):
    task: InferenceTask | Literal["event_steps"] = "full"
    event: str | None = None


class RecordedCaptionInput(CaptionWindowParameters, RecordedCaptionMode):
    pass


class CaptionDefinition(SemanticCaptionParameters, RecordedCaptionMode):
    # Historical definitions did not record the mode, including snapshot-bound clips.
    result_mode: Literal["legacy_clips", "annotations"] = "legacy_clips"
    profile: dict[str, JsonValue] = Field(description="固定的模型运行配置与版本身份。")
    assembly_policy: str | None = None
    planner_version: str
    window_plan_sha256: str


class WindowCounts(Contract):
    pending: Count
    running: Count
    succeeded: Count
    failed: Count


class CaptionTask(Contract):
    history: TaskHistory | None = None
    id: UUID
    idempotency_key: str
    definition_sha256: str
    model_revision: str
    active_run_id: UUID | None
    status: TaskStatus
    requested_action: TaskControlAction | None
    total: Positive
    created_at: str
    started_at: str
    finished_at: str | None
    error_code: str | None
    definition: CaptionDefinition
    counts: WindowCounts
    progress: float = Field(ge=0, le=1)
    result_kind: Literal["semantic_candidates", "annotations"]
    result_mode: Literal["annotations", "legacy_clips"] | None = None
    candidate_segment_count: Count | None = None
    incomplete_sample_count: Count | None = None
    gap_count: Count | None = None
    needs_review_count: Count | None = None
    skipped_layer_sample_count: Count | None = None
    language: Literal["en", "zh-CN"]
    task_no: Count
    input_label: str
    output_label: str
    submitted_count: Positive
    progress_completed_count: Count
    clip_count: Count
    available_actions: list[TaskAction]
    # Batch tasks omit dataset fields, list projections omit runtime decorations.
    task_id: UUID | None = None
    input_version_id: UUID | None = None
    output_version_id: UUID | None = None
    dataset_id: UUID | None = None
    input_version_no: Positive | None = None
    output_version_no: Positive | None = None
    phase: str | None = None
    publication_state: str | None = None
    progress_unit: Literal["samples", "windows"] | None = None
    cross_window_merge: str | None = None


class CaptionTaskPage(Contract):
    items: list[CaptionTask]
    total: Count
    page: Positive
    page_size: Positive
    capacity: CaptionCapacity


class ClipProvenance(Contract):
    normalization_id: UUID
    partition: str
    hand_annotations: Literal["not_inherited", "inherited"]


class CaptionClip(Contract):
    id: UUID
    task_id: UUID
    input_item_id: UUID
    output_item_id: UUID
    source_revision_id: UUID
    recording_id: UUID
    video_stream_id: UUID
    video_asset_id: UUID
    sample_name: str
    start_us: Count
    end_us: Positive
    description: str
    needs_review: StrictBool
    output_version_id: UUID
    video_url: str
    thumbnail_url: str
    duration_us: Positive
    provenance: ClipProvenance


class CaptionClipPage(Contract):
    items: list[CaptionClip]
    total: Count
    page: Positive
    page_size: Positive


class CaptionWindowResult(Contract):
    id: UUID
    task_id: UUID
    position: Count
    run_id: UUID | None
    status: Literal["pending", "running", "succeeded", "failed"]
    normalization_id: UUID | None
    error_code: str | None
    cached: Literal[0, 1]
    generation_id: UUID | None
    input: RecordedCaptionInput
    source: dict[str, JsonValue] = Field(description="已固定的批次成员或数据集成员及视频资产引用。")
    result: CaptionNormalization | None


class CaptionResults(Contract):
    items: list[CaptionWindowResult]
    offset: Count
    limit: Positive
    result_kind: Literal["semantic_candidates"]
    time_axis: Literal["video_first_valid_pts"]
    recording_time_mapping: Literal["not_applied"]
    cross_window_merge: Literal["not_applied"]
