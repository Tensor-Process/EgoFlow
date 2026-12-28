"""Episode-local annotations. Scope timestamps alone use the recording clock."""

from dataclasses import dataclass
from typing import Annotated, Literal, Self

from pydantic import Field, StringConstraints, model_validator

from egoflow.core.contracts import Contract, Count, NonEmpty, Positive
from egoflow.datasets.versioning.contracts import Commit, Name

# Legacy physical clips filled uncovered intervals with localized text.
MISSING_CAPTION_ZH = "该片段未生成可靠描述。"
MISSING_CAPTION_EN = "No reliable description was generated."

Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8192)
]
Review = Literal["unreviewed", "needs_review", "approved", "rejected"]


class AnnotationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class AnnotationScope(Contract):
    recording_id: str
    source_revision_id: str
    episode_id: str | None
    reference_stream_id: str
    start_us: Count
    end_us: Positive

    @property
    def duration_us(self) -> int:
        return self.end_us - self.start_us


class Interval(Contract):
    start_us: Count
    end_us: Positive


class Segment(Interval):
    segment_id: str
    revision_id: str
    track: str
    description: str
    review_state: Review
    origin: str


class AnnotationState(Contract):
    scope: AnnotationScope
    semantic_id: str | None
    description: str | None
    segment_set_id: str | None
    segments: tuple[Segment, ...]


@dataclass(frozen=True)
class PreviewSource:
    state: AnnotationState
    sample_name: str
    version_no: int
    hand_id: str | None
    calibration_id: str | None


class CandidateMember(Contract):
    item_id: str
    normalization_id: str | None


class EpisodePreview(AnnotationState):
    snapshot_id: str
    item_id: str
    sample_name: str
    hand_id: str | None
    calibration_id: str | None
    video_url: str
    hands_url: str | None
    gaps: tuple[Interval, ...]
    covered_us: int
    duration_us: int
    gap_count: int
    needs_review_count: int
    segment_count: int


class Add(Interval):
    op: Literal["add"]
    client_id: Name
    track: Name = "main"
    description: Description


class Existing(Contract):
    segment_id: NonEmpty
    expected_revision_id: NonEmpty


class Edit(Existing):
    op: Literal["edit"]
    start_us: Count | None = None
    end_us: Positive | None = None
    description: Description | None = None
    review_state: Review | None = None

    @model_validator(mode="after")
    def fields(self) -> Self:
        if (self.start_us is None) != (self.end_us is None):
            raise ValueError("请同时提交起止时间")
        if self.start_us is None and self.description is None and self.review_state is None:
            raise ValueError("缺少区间修改")
        return self


class Remove(Existing):
    op: Literal["remove"]


class EditOverview(Contract):
    op: Literal["edit_overview"]
    description: Description


Operation = Annotated[Add | Edit | Remove | EditOverview, Field(discriminator="op")]


class SaveEdits(Commit):
    item_id: NonEmpty
    expected_segment_set_id: NonEmpty | None
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=1000)


class EpisodeFork(Contract):
    name: Name
    request_id: Name
    item_id: NonEmpty
    expected_segment_set_id: None = None
    operations: tuple[Operation, ...] = Field(default=(), max_length=1000)


class SaveResult(Contract):
    snapshot_id: str
    revision: int
    changed: bool
    created_ids: dict[str, str]


@dataclass(frozen=True)
class EditPlan:
    description: str | None
    segments: tuple[Segment, ...]
    created_ids: dict[str, str]
