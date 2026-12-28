"""Pure rules shared by manual edits, model results and timeline reads."""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from egoflow.datasets.annotations.model import (
    Add,
    AnnotationError,
    AnnotationState,
    EditOverview,
    EditPlan,
    EpisodeFork,
    Interval,
    Remove,
    SaveEdits,
    Segment,
)

MANUAL_POLICY = "manual/1"


@dataclass(frozen=True)
class TimelineSummary:
    gaps: tuple[Interval, ...]
    covered_us: int
    needs_review_count: int


def summarize(segments: Sequence[Segment], duration_us: int) -> TimelineSummary:
    gaps = coverage_gaps(segments, duration_us)
    return TimelineSummary(
        gaps,
        duration_us - sum(g.end_us - g.start_us for g in gaps),
        sum(s.review_state == "needs_review" for s in segments),
    )


def coverage_gaps(intervals: Iterable[Interval], duration_us: int) -> tuple[Interval, ...]:
    """Complement of the union. Concurrent tracks must not double-count coverage."""
    gaps = []
    cursor = 0
    for item in sorted(intervals, key=lambda x: x.start_us):
        if item.start_us > cursor:
            gaps.append(Interval(start_us=cursor, end_us=item.start_us))
        cursor = max(cursor, item.end_us)
    if cursor < duration_us:
        gaps.append(Interval(start_us=cursor, end_us=duration_us))
    return tuple(gaps)


def validate_tracks(segments: Iterable[Segment], duration_us: int) -> tuple[Segment, ...]:
    ordered = sorted(segments, key=lambda s: (s.start_us, s.track, s.end_us, s.segment_id))
    last: dict[str, Segment] = {}
    for s in ordered:
        if not 0 <= s.start_us < s.end_us <= duration_us:
            raise AnnotationError("OUT_OF_RANGE", f"动作 {s.segment_id} 超出任务范围或起止时间无效")
        previous = last.get(s.track)
        if previous and s.start_us < previous.end_us:
            raise AnnotationError(
                "TRACK_OVERLAP", f"同轨动作重叠 {previous.segment_id} / {s.segment_id}"
            )
        last[s.track] = s
    return tuple(ordered)


def apply_patch(
    base: AnnotationState, command: SaveEdits | EpisodeFork, new_id: Callable[[], str]
) -> EditPlan:
    if command.expected_segment_set_id != base.segment_set_id:
        raise AnnotationError("REVISION_CONFLICT", "区间方案已改变")
    description = base.description
    current = {s.segment_id: s for s in base.segments}
    touched: set[str] = set()
    created: dict[str, str] = {}
    overview_seen = False
    for op in command.operations:
        if isinstance(op, EditOverview):
            if overview_seen:
                raise AnnotationError("DUPLICATE_EDIT", "重复修改长程描述")
            description = op.description
            overview_seen = True
            continue
        if isinstance(op, Add):
            if op.client_id in created:
                raise AnnotationError("DUPLICATE_EDIT", "重复的新增动作编号")
            sid = new_id()
            created[op.client_id] = sid
            current[sid] = Segment(
                segment_id=sid,
                revision_id=new_id(),
                start_us=op.start_us,
                end_us=op.end_us,
                track=op.track,
                description=op.description,
                review_state="unreviewed",
                origin="human",
            )
            continue
        old = current.get(op.segment_id)
        if not old or old.revision_id != op.expected_revision_id or op.segment_id in touched:
            raise AnnotationError("REVISION_CONFLICT", f"动作修订不匹配 {op.segment_id}")
        touched.add(op.segment_id)
        if isinstance(op, Remove):
            del current[op.segment_id]
            continue
        updated = old.model_copy(
            update=op.model_dump(
                exclude_none=True,
                exclude={"op", "segment_id", "expected_revision_id", "review_state"},
            )
        )
        review = op.review_state or ("unreviewed" if updated != old else old.review_state)
        if updated != old or review != old.review_state:
            current[op.segment_id] = updated.model_copy(
                update={"revision_id": new_id(), "origin": "human", "review_state": review}
            )
    return EditPlan(description, validate_tracks(current.values(), base.scope.duration_us), created)
