"""Dataset membership and first-frame previews; independent of storage and decoders."""

from dataclasses import dataclass
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from egoflow.core.contracts import Contract, Count, Entity, NonEmpty, Positive
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset


class GalleryError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class HandTrack:
    source: Literal["egodex", "egohand"]
    video: Asset
    artifact: Asset
    camera: CameraIntrinsics
    rotation_ccw: int
    frame_count: int
    first_frame: int = 0
    stop_frame: int | None = None
    first_pts_us: int = 0


class HandOverlay(Contract):
    source: Literal["egodex", "egohand"]
    width: Positive
    height: Positive
    edges: list[tuple[int, int]]
    timestamp_us: list[int]
    # Each frame holds 25 left then 25 right (x,y) pairs, flattened. -1 means absent.
    points: list[list[int]]
    next_us: int | None


class DatasetRename(Contract):
    name: str = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def named(self) -> Self:
        if not self.name.strip():
            raise ValueError("dataset name is required")
        return self


class DatasetCreate(DatasetRename):
    format_type: Literal["egodex", "raw_video"] = "egodex"


class DatasetDelete(Contract):
    confirm: Literal["delete_all_versions"]


class Dataset(Entity):
    name: NonEmpty
    format_type: Literal["egodex", "raw_video"] = "egodex"


class DatasetSampleRef(Contract):
    sample_id: UUID
    sample_name: NonEmpty
    source_revision_id: UUID
    recording_id: UUID
    video_stream_id: UUID
    source_video_asset_id: UUID


class ThumbnailRenderRequest(Contract):
    source_video_asset_id: UUID
    video_stream_id: UUID
    kind: Literal["original", "hand"]
    frame_index: Literal[0] = 0
    base_thumbnail_id: UUID | None = None
    hand_normalization_id: UUID | None = None
    calibration_id: UUID | None = None
    renderer_version: Literal["first-frame/1"] = "first-frame/1"
    max_width: Literal[640] = 640
    max_height: Literal[360] = 360

    @model_validator(mode="after")
    def references(self) -> Self:
        refs = (self.base_thumbnail_id, self.hand_normalization_id, self.calibration_id)
        if self.kind == "hand" and not all(refs):
            raise ValueError("hand preview requires base, normalization and calibration")
        if self.kind == "original" and any(refs):
            raise ValueError("original preview cannot refer to a hand result")
        return self


class ThumbnailView(Contract):
    id: UUID
    status: Literal["pending", "running", "ready", "failed", "missing"]
    filename: NonEmpty
    url: NonEmpty | None
    draw_state: str
    error_code: str | None = None


class EgoDexSummary(Contract):
    task: str | None
    description: str | None
    description_key: str | None
    objects: tuple[str, ...]
    verbs: tuple[str, ...]
    environment: str | None
    frame_count: Positive
    duration_us: Positive | None
    hand_joint_count: Count
    confidence_count: Count
    mean_hand_confidence: float | None = Field(ge=0, le=1)
    tracked_frames: Count
    image_width: Positive
    image_height: Positive
    intrinsic: tuple[tuple[float, float, float], ...] = Field(min_length=3, max_length=3)
    projection: Literal["PINHOLE"] = "PINHOLE"
    verification_state: Literal["estimated"] = "estimated"


class TaskSnapshot(Contract):
    snapshot_id: UUID
    snapshot_no: Positive
    branch_name: NonEmpty
    state: Literal["pending", "committed", "detached", "unchanged"]


class SnapshotSemantic(Contract):
    source: Literal["egodex", "clip", "manual", "none"]
    description: str | None


class DatasetSampleView(DatasetSampleRef):
    has_hand_annotation: bool
    hand_source: Literal["egodex", "egohand"] | None = None
    # A native preview on an unfinished task is independent of the task's result.
    egodex_preview_snapshot_id: UUID | None = None
    egodex: EgoDexSummary | None = None
    snapshot_semantic: SnapshotSemantic | None = None
    hand_job_status: str | None
    annotation_note: str | None = None
    active_hand_normalization_id: UUID | None
    original: ThumbnailView | None
    hand: ThumbnailView | None
    display_kind: Literal["original", "hand"] | None
    display_url: NonEmpty | None
    fallback_reason: str | None = None
    task_sample_status: Literal["pending", "running", "succeeded", "error", "unknown"] | None = None


class AnnotationCounts(Contract):
    all: Count
    hand: Count
    none: Count

    @model_validator(mode="after")
    def partition(self) -> Self:
        if self.all != self.hand + self.none:
            raise ValueError("annotation counts must partition all samples")
        return self


class DatasetSamplePage(Contract):
    schema_version: Literal["dataset-sample-page/1"] = "dataset-sample-page/1"
    dataset_id: UUID
    dataset_version: Positive
    task_snapshot: TaskSnapshot | None = None
    filter: Literal["all", "hand", "none"]
    counts: AnnotationCounts
    items: tuple[DatasetSampleView, ...]
    next_cursor: str | None
