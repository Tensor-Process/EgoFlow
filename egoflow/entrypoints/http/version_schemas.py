"""Typed history projections documented by the workbench API."""

from pydantic import RootModel

from egoflow.core.contracts import Contract
from egoflow.datasets.annotations.episodes import SnapshotCounts
from egoflow.datasets.annotations.model import AnnotationScope, Segment
from egoflow.datasets.preview_contracts import EgoDexSummary
from egoflow.datasets.versioning.contracts import Merge, Side


class Created(Contract):
    id: str


class CreatedBranch(Created):
    head_id: str


class Branch(CreatedBranch):
    dataset_id: str
    name: str
    revision: int
    archived: int
    created_at: str


class Snapshot(Created):
    dataset_id: str
    snapshot_no: int
    version_id: str
    operation: str
    message: str
    created_at: str
    manifest_sha256: str
    manifest_version: int = 1
    source_id: str | None
    request_id: str | None
    request_sha256: str | None


class SnapshotSummary(Snapshot, SnapshotCounts):
    version_no: int
    sample_count: int
    parents: list[str]


class ReleaseRecord(Created):
    dataset_id: str
    name: str
    snapshot_id: str
    message: str
    created_at: str


class TaskTarget(Contract):
    snapshot_id: str
    snapshot_no: int
    branch_id: str | None
    name: str | None
    revision: int | None


class TaskOutput(Contract):
    task_id: str
    dataset_id: str
    branch_id: str
    input_id: str
    revision: int
    kind: str
    result_id: str | None
    state: str
    created_at: str


class PendingPlan(Created):
    spec: str
    created_at: str


class Overview(Created):
    name: str
    format_type: str
    snapshots: list[SnapshotSummary]
    branches: list[Branch]
    releases: list[ReleaseRecord]
    tasks: list[TaskOutput]
    plans: list[PendingPlan]


class Selection(Contract):
    action_id: str | None = None
    parent_snapshot_id: str | None = None
    parent_set_id: str | None = None
    action_revision_id: str | None = None
    first_frame: int | None = None
    stop_frame: int | None = None
    first_pts_us: int | None = None
    auxiliary_asset_id: str | None = None
    segment_id: str | None = None
    action_track: str | None = None
    original_action: str | None = None
    parent_description: str | None = None
    parent_position: int | None = None
    segment_set_id: str | None = None
    segment_count: int | None = None
    covered_us: int | None = None
    dataset_id: str
    snapshot_id: str
    item_id: str
    video_stream_id: str
    hand_id: str | None
    semantic_id: str | None
    calibration_id: str | None
    sample_name: str
    position: int
    origin_item_id: str | None
    video_asset_id: str
    video_sha256: str
    native_hand_id: str | None
    normalization_id: str | None
    hand_asset_id: str | None
    parent_hand_id: str | None
    native_semantic_id: str | None
    clip_id: str | None
    description: str | None
    start_us: int | None
    end_us: int | None
    input_item_id: str | None


class BrowserItem(Selection):
    gap_count: int
    egodex: EgoDexSummary | None
    base_thumbnail_id: str | None
    hand_thumbnail_id: str | None


class EpisodeCard(BrowserItem):
    projected_segments: tuple[Segment, ...] | None


class EpisodePage(Contract):
    total: int
    segment_count: int
    gap_count: int
    items: list[EpisodeCard]


class SampleList(RootModel[list[BrowserItem]]):
    pass


class ReleasedSegments(Contract):
    scope: AnnotationScope
    segments: list[Segment]


class Manifest(Contract):
    segment_sets: dict[str, ReleasedSegments] | None = None
    schema_version: int
    release: ReleaseRecord
    snapshot: Snapshot
    items: list[Selection]


class Change(Contract):
    name: str
    stream: str
    changes: list[str]


class Comparison(RootModel[list[Change]]):
    pass


class MergePlan(Created):
    dataset_id: str
    request_id: str
    spec: Merge
    base_id: str | None
    revision: int
    choices: dict[str, Side]
    conflicts: dict[str, str]
    result_id: str | None
    cancelled: int
    created_at: str
    changes: list[Change]
    count: int
    previous_count: int


class Cancel(Contract):
    revision: int
