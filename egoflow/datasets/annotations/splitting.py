"""Deterministic selection of logical actions on immutable episode clocks."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import Field, model_validator

from egoflow.core.contracts import Contract, NonEmpty, content_digest
from egoflow.datasets.annotations.episodes import missing_caption
from egoflow.datasets.annotations.lineage import TimeRange
from egoflow.datasets.annotations.model import Segment
from egoflow.datasets.annotations.timeline import summarize
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.versioning.contracts import BranchCreate, Commit, Message, Name, Target


@dataclass(frozen=True)
class FrameSource:
    video: Asset
    track: int
    count: int | None
    first: int
    stop: int
    origin: int
    camera: CameraIntrinsics | None
    auxiliary: Asset | None


class Selection(Contract):
    snapshot_id: NonEmpty
    # None is the explicit whole snapshot. An empty checklist must never mean all.
    item_ids: tuple[NonEmpty, ...] | None = Field(default=None, min_length=1)
    review: Literal["default", "approved", "all"] = "default"
    track: Name | None = None
    excluded_revisions: tuple[NonEmpty, ...] = ()

    @model_validator(mode="after")
    def unique(self) -> Self:
        for values in (self.item_ids or (), self.excluded_revisions):
            if len(set(values)) != len(values):
                raise ValueError("样本或动作选择重复")
        return self


class Split(Contract):
    selection: Selection
    target: BranchCreate | Target
    plan_id: NonEmpty
    message: Message = "拆分为独立动作样本"
    request_id: Name

    @model_validator(mode="after")
    def same_snapshot(self) -> Self:
        if self.target.snapshot_id != self.selection.snapshot_id:
            raise ValueError("输出目标必须从预览的快照开始")
        return self


class RemoveActions(Commit):
    action_ids: tuple[NonEmpty, ...] = Field(min_length=1)


class Result(Contract):
    snapshot_id: str
    branch_id: str
    sample_count: int


class EpisodeChoice(Contract):
    item_id: str
    name: str
    segment_set_id: str | None
    count: int


class Action(Contract):
    item_id: str
    segment_id: str
    revision_id: str
    track: str
    description: str
    start_us: int
    end_us: int
    first_frame: int
    stop_frame: int
    first_pts_us: int
    ordinal: int


class Plan(Contract):
    plan_id: str
    episodes: list[EpisodeChoice]
    tracks: list[str]
    actions: list[Action]
    excluded: dict[str, int]
    parents: int
    empty: int
    hands: int
    calibrations: int
    auxiliary: int
    gap_us: int
    overlap_us: int


@dataclass(frozen=True)
class Source:
    item_id: str
    name: str
    set_id: str | None
    offset: int
    duration: int
    stream: str
    hand: str | None
    calibration: str | None
    auxiliary: str | None
    segments: tuple[Segment, ...]

    @property
    def timeline_status(self) -> Literal["annotated", "empty", "missing"]:
        if self.segments:
            return "annotated"
        return "empty" if self.set_id is not None else "missing"


def rejection(segment: Segment, selection: Selection) -> str | None:
    if selection.track and segment.track != selection.track:
        return "other_track"
    if segment.review_state == "rejected":
        return "rejected"
    if missing_caption(segment.description):
        return "no_description"
    if selection.review == "approved" and segment.review_state != "approved":
        return "not_approved"
    if selection.review == "default" and segment.review_state == "needs_review":
        return "needs_review"
    return None


@dataclass(frozen=True)
class ActionFilter:
    selection: Selection
    omitted: frozenset[str]
    query: str

    @classmethod
    def create(cls, selection: Selection, query: str = "") -> "ActionFilter":
        return cls(selection, frozenset(selection.excluded_revisions), query.strip().casefold())

    def reason(self, segment: Segment, duration: int) -> str | None:
        if not 0 <= segment.start_us < segment.end_us <= duration:
            return "out_of_range"
        if reason := rejection(segment, self.selection):
            return reason
        if segment.revision_id in self.omitted:
            return "unchecked"
        if self.query and self.query not in segment.description.casefold():
            return "query"
        return None

    def needs_clock(self, source: Source) -> bool:
        return any(self.reason(s, source.duration) is None for s in source.segments)


def plan_segments(
    sources: Sequence[Source],
    selection: Selection,
    times: Mapping[str, Sequence[int]],
    *,
    query: str = "",
) -> Plan:
    wanted = (
        set(selection.item_ids) if selection.item_ids is not None else {s.item_id for s in sources}
    )
    if not wanted or wanted.difference(s.item_id for s in sources):
        raise ValueError("请选择该快照中的有效样本")
    rules = ActionFilter.create(selection, query)
    unmatched = set(rules.omitted)
    reasons: Counter[str] = Counter()
    actions: list[Action] = []
    choices = []
    tracks: set[str] = set()
    parents = hands = cameras = auxiliary = gap = overlap = 0
    for source in sources:
        choices.append(
            EpisodeChoice(
                item_id=source.item_id,
                name=source.name,
                segment_set_id=source.set_id,
                count=len(source.segments),
            )
        )
        if source.item_id not in wanted:
            continue
        tracks.update(s.track for s in source.segments)
        included: list[Segment] = []
        for ordinal, s in enumerate(source.segments, 1):
            # A union can contain several action identities for one pinned revision.
            unmatched.discard(s.revision_id)
            reason = rules.reason(s, source.duration)
            if reason:
                reasons[reason] += 1
                continue
            pts = times[source.item_id]
            start, stop = source.offset + s.start_us, source.offset + s.end_us
            frames = TimeRange(start_us=start, end_us=stop).frames(pts)
            if frames is None:
                reasons["no_frame"] += 1
                continue
            included.append(s)
            actions.append(
                Action(
                    item_id=source.item_id,
                    segment_id=s.segment_id,
                    revision_id=s.revision_id,
                    track=s.track,
                    description=s.description,
                    start_us=start,
                    end_us=stop,
                    first_frame=frames.first,
                    stop_frame=frames.stop,
                    first_pts_us=frames.origin_us,
                    ordinal=ordinal,
                )
            )
        parents += int(bool(included))
        hands += len(included) if source.hand else 0
        cameras += len(included) if source.calibration else 0
        auxiliary += len(included) if source.auxiliary else 0
        coverage = summarize(included, source.duration).covered_us
        gap += source.duration - coverage
        overlap += sum(s.end_us - s.start_us for s in included) - coverage
    if unmatched:
        raise ValueError("排除的动作不属于所选快照范围")
    fingerprint = content_digest(
        [
            selection.model_dump(mode="json"),
            [a.model_dump() for a in actions],
            [
                [s.item_id, s.set_id, s.stream, s.hand, s.calibration, s.auxiliary]
                for s in sources
                if s.item_id in wanted
            ],
        ]
    )
    return Plan(
        plan_id=fingerprint,
        episodes=choices,
        tracks=sorted(tracks),
        actions=actions,
        excluded=dict(reasons),
        parents=parents,
        empty=len(wanted) - parents,
        hands=hands,
        calibrations=cameras,
        auxiliary=auxiliary,
        gap_us=gap,
        overlap_us=overlap,
    )
