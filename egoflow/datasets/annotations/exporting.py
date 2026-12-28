"""Release-scoped training units, independent of storage and media codecs."""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal, Self

from pydantic import Field, model_validator

from egoflow.core.contracts import Contract, NonEmpty, Sha256, content_digest
from egoflow.datasets.annotations.episodes import EpisodeStats
from egoflow.datasets.annotations.lineage import FrameRange, Lineage, TimeRange
from egoflow.datasets.annotations.model import Segment
from egoflow.datasets.annotations.splitting import Action, Selection, Source, plan_segments
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.versioning.contracts import Name

Unit = Literal["episode", "segment"]
VERSION = "egoflow.training/1"


class ExportSpec(Contract):
    unit: Unit
    format: Literal["jsonl", "csv"] = "jsonl"
    media: Literal["reference", "mp4"] = "reference"
    track: Name | None = None
    review: Literal["default", "approved", "all"] | None = None
    query: str = Field(default="", max_length=256)
    excluded_revisions: tuple[NonEmpty, ...] = ()
    item_ids: tuple[NonEmpty, ...] | None = Field(default=None, min_length=1)
    parent_release_id: NonEmpty | None = None
    missing: Literal["block", "skip"] = "block"
    hands: bool = True
    calibration: bool = True
    sensors: bool = True
    context: bool = False
    mask: bool = False
    sampling: Literal["episode", "record"] = "episode"
    eval_percent: int = Field(default=10, ge=0, le=100, strict=True)

    @model_validator(mode="after")
    def compatible(self) -> Self:
        if self.unit == "segment" and (self.mask or self.parent_release_id):
            raise ValueError("父版本和区间监督掩码只用于长程记录")
        if self.unit == "episode" and self.context:
            raise ValueError("仅动作记录可附加父任务上下文")
        return self

    @property
    def filters_actions(self) -> bool:
        # An omitted review policy permits an unannotated whole episode.
        return bool(
            self.query.strip() or self.track or self.excluded_revisions or self.review is not None
        )


class ExportCommand(Contract):
    spec: ExportSpec
    plan_id: Sha256
    request_id: Name
    confirm_parent: bool = False


class ParentChoice(Contract):
    snapshot_id: str
    release_id: str | None
    name: str | None
    snapshot_no: int
    episodes: int
    members: int
    changed: int


class Receipt(Contract):
    id: str
    release_id: str
    source_release_id: str
    snapshot_id: str
    manifest_sha256: Sha256
    plan_id: Sha256
    created_at: str
    records: int
    frames: int
    duration_us: int
    sha256: Sha256
    size_bytes: int
    version: str


class Delivery(Receipt):
    spec: ExportSpec


class ExportInfo(Contract):
    episode_projection: bool = False
    unit: Unit
    members: int
    parents: list[ParentChoice]
    history: list[Delivery]


class Estimate(Contract):
    episode_stats: EpisodeStats | None
    plan_id: Sha256
    release_id: str
    source_release_id: str
    snapshot_id: str
    manifest_sha256: Sha256
    members: int
    episodes: int
    segments: int
    records: int
    duration_us: int
    frames: int
    hands: int
    calibrations: int
    sensors: int
    train: int
    evaluation: int
    tracks: list[str]
    excluded: dict[str, int]
    missing: list[str]
    parent_extra: int
    changed: int
    warnings: list[str]
    blocked: str | None


@dataclass(frozen=True, kw_only=True)
class Prediction:
    """Immutable inference inputs for the selected revision, including inherited clips."""

    normalized: Asset
    raw: Asset | None
    parser: str
    job_id: str | None
    intrinsics_sha256: str


@dataclass(frozen=True, kw_only=True)
class Media:
    video: Asset
    track: int
    count: int | None
    hands: Asset | None
    auxiliary: Asset | None
    camera: CameraIntrinsics | None
    original_hdf5: Asset | None = None
    prediction: Prediction | None = None


@dataclass(frozen=True, kw_only=True)
class Member:
    source: Source
    media: Media
    # The pinned parent is also the grouping key for train/evaluation and sampling.
    episode_id: str
    lineage: Lineage
    action_id: str | None = None
    action_label_id: str | None = None
    binding: FrameRange | None = None

    def episode_range(self, segment: Segment) -> TimeRange:
        local = TimeRange(start_us=segment.start_us, end_us=segment.end_us)
        parent = self.lineage.clip_range
        if parent is None:
            return local
        return local.relative_to(parent) if self.binding else parent


@dataclass(frozen=True, kw_only=True)
class Basis:
    release_id: str
    release_snapshot: str
    source_release_id: str
    snapshot_id: str
    manifest_sha256: str
    members: int
    selected: tuple[Member, ...]
    episode_stats: EpisodeStats | None
    parent: ParentChoice | None = None
    retained: frozenset[str] = frozenset()
    # Release member ids before projection onto a root episode.
    source_items: tuple[tuple[str, str], ...] = ()

    @property
    def child(self) -> bool:
        return any(m.lineage.unit == "segment" for m in self.selected)

    def action_selection(self, spec: ExportSpec) -> Selection:
        # The repository already applied release item IDs before projecting onto parents.
        return Selection(
            snapshot_id=self.snapshot_id,
            track=spec.track,
            review=spec.review or ("all" if self.child else "default"),
            excluded_revisions=spec.excluded_revisions,
        )


@dataclass(frozen=True, kw_only=True)
class Row:
    member: Member
    action: Action | None
    matched: tuple[Action, ...]
    start: int
    end: int
    first: int
    stop: int
    origin: int
    partition: str

    @property
    def duration(self) -> int:
        return self.end - self.origin


@dataclass(frozen=True)
class TrainingPlan:
    estimate: Estimate
    rows: list[Row]
    times: Mapping[str, Sequence[int]]


def partition(episode_id: str, percent: int) -> str:
    # Stable across releases, child removal and output formats. No per-row RNG.
    bucket = int(content_digest(["episode-group-v1", episode_id])[:12], 16) % 100
    return "evaluation" if bucket < percent else "train"


def _episode_row(
    member: Member, matches: tuple[Action, ...], pts: Sequence[int], group: str
) -> Row:
    source = member.source
    interval = TimeRange(start_us=source.offset, end_us=source.offset + source.duration)
    frames = interval.frames(pts)
    if frames is None:
        raise ValueError(f"{source.name} 的任务范围内没有视频帧")
    return Row(
        member=member,
        action=None,
        matched=matches,
        partition=group,
        start=interval.start_us,
        end=interval.end_us,
        first=frames.first,
        stop=frames.stop,
        origin=frames.origin_us,
    )


def _action_row(member: Member, action: Action, group: str) -> Row:
    frames = FrameRange(
        first=action.first_frame, stop=action.stop_frame, origin_us=action.first_pts_us
    )
    if member.binding and member.binding != frames:
        raise ValueError("动作样本的源帧映射已改变")
    return Row(
        member=member,
        action=action,
        matched=(action,),
        partition=group,
        start=action.start_us,
        end=action.end_us,
        first=frames.first,
        stop=frames.stop,
        origin=frames.origin_us,
    )


def _warnings(basis: Basis, spec: ExportSpec) -> list[str]:
    warnings: list[str] = []
    if spec.format == "csv" and spec.unit == "episode":
        warnings.append("完整动作时间轴单独保存在 segments.csv。")
    if spec.media == "reference":
        warnings.append("视频引用包含本机文件路径，训练时需要原视频。")
    if spec.mask:
        warnings.append("监督掩码仅覆盖符合筛选条件的有效动作帧。")
    if basis.parent:
        warnings.append("将读取固定的父任务全文和完整时间轴。子样本修订不会覆盖父侧标签。")
    return warnings


def _fingerprint(basis: Basis, spec: ExportSpec, rows: list[Row]) -> str:
    return content_digest(
        [
            VERSION,
            basis.release_id,
            basis.release_snapshot,
            basis.source_release_id,
            basis.snapshot_id,
            basis.manifest_sha256,
            spec.model_dump(mode="json"),
            [
                [
                    r.member.source.item_id,
                    r.member.episode_id,
                    r.member.lineage.root.snapshot,
                    r.member.lineage.root.item,
                    r.first,
                    r.stop,
                    r.origin,
                    r.end,
                    r.partition,
                    [a.revision_id for a in r.matched],
                    r.member.media.video.sha256,
                    r.member.source.hand,
                    r.member.source.calibration,
                    r.member.source.auxiliary,
                ]
                for r in rows
            ],
        ]
    )


def plan_export(basis: Basis, spec: ExportSpec, times: Mapping[str, Sequence[int]]) -> TrainingPlan:
    members = basis.selected
    child = basis.child
    selection = basis.action_selection(spec)
    rows: list[Row] = []
    by_item: dict[str, list[Action]] = {}
    reasons: Counter[str] = Counter()
    missing: list[str] = []
    tracks: list[str] = []
    if members:
        plan = plan_segments(
            [m.source for m in members],
            selection,
            {m.source.item_id: times[m.source.stream] for m in members if m.source.stream in times},
            query=spec.query,
        )
        reasons.update(plan.excluded)
        tracks = plan.tracks
        for a in plan.actions:
            by_item.setdefault(a.item_id, []).append(a)
    filtering = spec.filters_actions
    for member in members:
        source = member.source
        matches = tuple(by_item.get(source.item_id, ()))
        if not matches and not child and (not filtering or not source.segments):
            missing.append(source.name)
        group = partition(member.episode_id, spec.eval_percent)
        if spec.unit == "episode":
            if not matches and filtering:
                continue
            pts = times[source.stream]
            rows.append(_episode_row(member, matches, pts, group))
        else:
            rows.extend(_action_row(member, a, group) for a in matches)

    blocked = None
    if not rows:
        blocked = "没有可导出的记录，请检查区间标注及筛选条件"
    elif missing and spec.unit == "segment" and spec.missing == "block":
        blocked = "部分任务缺少可用动作，请确认跳过或先补充标注"
    extra = (
        sum(s.revision_id not in basis.retained for r in rows for s in r.member.source.segments)
        if basis.parent
        else 0
    )
    train = sum(r.partition == "train" for r in rows)
    estimate = Estimate(
        plan_id=_fingerprint(basis, spec, rows),
        release_id=basis.release_id,
        source_release_id=basis.source_release_id,
        snapshot_id=basis.snapshot_id,
        manifest_sha256=basis.manifest_sha256,
        members=basis.members,
        episode_stats=basis.episode_stats,
        episodes=len({r.member.episode_id for r in rows}),
        segments=sum(map(len, by_item.values())),
        records=len(rows),
        duration_us=sum(r.duration for r in rows),
        frames=sum(r.stop - r.first for r in rows),
        hands=sum(r.member.media.hands is not None for r in rows),
        calibrations=sum(r.member.media.camera is not None for r in rows),
        sensors=sum(r.member.media.auxiliary is not None for r in rows),
        train=train,
        evaluation=len(rows) - train,
        tracks=tracks,
        excluded=dict(reasons),
        missing=missing,
        parent_extra=extra,
        changed=basis.parent.changed if basis.parent else 0,
        warnings=_warnings(basis, spec),
        blocked=blocked,
    )
    return TrainingPlan(estimate, rows, times)
