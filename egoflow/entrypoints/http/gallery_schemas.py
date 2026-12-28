"""Dataset versions, gallery counts and local directory results."""

from typing import Literal
from uuid import UUID

from egoflow.core.contracts import Contract, Count, Positive
from egoflow.datasets.annotations.episodes import EpisodeStats

PublicationState = Literal["draft", "building", "published", "failed", "aborted"]
ImportStatus = Literal["created", "importing", "succeeded", "failed"]


class DatasetVersionRecord(Contract):
    id: UUID
    dataset_id: UUID
    version_no: Positive
    import_status: ImportStatus | None
    created_at: str
    imported_at: str | None
    directory_uri: str | None
    stage: str
    total_count: Count
    completed_count: Count
    error_code: str | None
    error_detail: str | None
    origin_kind: Literal["import", "cleaning", "semantic", "merge", "split"]
    publication_state: PublicationState
    source_version_id: UUID | None
    published_at: str | None


class DatasetVersion(DatasetVersionRecord):
    name: str
    format_type: Literal["egodex", "raw_video"]
    semantic_task_id: UUID | None = None


class DatasetRow(Contract):
    episode_stats: EpisodeStats | None = None
    main_snapshot_no: int | None = None
    main_message: str | None = None
    snapshot_count: int = 0
    branch_count: int = 0
    release_count: int = 0
    snapshot_hands: int = 0
    snapshot_semantics: int = 0
    id: UUID
    name: str
    format_type: Literal["egodex", "raw_video"]
    created_at: str
    version_id: UUID
    version_no: Positive
    import_status: ImportStatus | None
    origin_kind: Literal["import", "cleaning", "semantic", "merge", "split"]
    publication_state: PublicationState
    stage: str
    total_count: Count
    completed_count: Count
    error_code: str | None
    sample_count: Count
    hand_task_active: Literal[0, 1]
    can_delete: bool
    delete_disabled_reason: str | None
    hand_count: Count | None
    semantic_count: Count = 0
    cleaned_count: Count | None


class DatasetList(Contract):
    datasets: list[DatasetRow]


class DatasetRenamed(Contract):
    id: UUID
    name: str
    created_at: str
    updated_at: str


class DatasetDeleted(Contract):
    deleted: Literal[True]


class DirectoryEntryView(Contract):
    name: str
    path: str


class DirectoryPageView(Contract):
    root: str
    path: str
    parent: str | None
    entries: list[DirectoryEntryView]
    next_offset: Count | None


class WebPicker(Contract):
    mode: Literal["web"]


class CancelledPicker(Contract):
    mode: Literal["native"]
    cancelled: Literal[True]


class SelectedDirectory(Contract):
    mode: Literal["native"]
    cancelled: Literal[False]
    directory: str
