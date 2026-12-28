"""Project stored action labels onto a pinned, episode-local clock."""

from collections.abc import Iterable

from egoflow.core.contracts import Contract, Count
from egoflow.datasets.annotations.lineage import PhysicalClip, TimeRange
from egoflow.datasets.annotations.model import (
    MISSING_CAPTION_EN,
    MISSING_CAPTION_ZH,
    Segment,
)


class EpisodeStats(Contract):
    """Whole snapshot before delivery filters, counted on the preview timeline."""

    episode_count: Count
    segment_count: Count
    gap_count: Count
    hand_count: Count
    semantic_count: Count
    calibration_count: Count


class SnapshotCounts(Contract):
    """Member counts for version operations, plus the projected preview totals."""

    clip_count: Count = 0
    action_count: Count = 0
    segment_count: Count
    annotated_timeline_count: Count
    hand_count: Count
    semantic_count: Count
    calibration_count: Count
    episode_stats: EpisodeStats | None


def missing_caption(description: str) -> bool:
    return description.strip() in {"", MISSING_CAPTION_ZH, MISSING_CAPTION_EN}


def physical_label(clip: PhysicalClip, duration: int, description: str | None) -> Segment:
    """A physical clip remains one local action even when it gains subintervals."""
    return Segment(
        segment_id=clip.id,
        revision_id=clip.id,
        track="main",
        start_us=0,
        end_us=duration,
        description=description or "",
        review_state="needs_review" if clip.needs_review else "unreviewed",
        origin="legacy_clip",
    )


def action_label(segment: Segment, description: str | None) -> Segment:
    if description == segment.description:
        return segment
    return segment.model_copy(
        update={"description": description or "", "review_state": "unreviewed"}
    )


def on_episode(label: Segment, clip: TimeRange | None, offset: int, *, logical: bool) -> Segment:
    if clip is None:
        return label
    interval = clip
    if logical:
        local = TimeRange(start_us=label.start_us, end_us=label.end_us)
        interval = local.relative_to(clip)
    return label.model_copy(
        update={"start_us": interval.start_us - offset, "end_us": interval.end_us - offset}
    )


def episode_labels(labels: Iterable[Segment], duration: int) -> tuple[Segment, ...]:
    """Placeholders leave a gap. Parallel legacy annotations keep their exact bounds."""
    ordered = sorted(labels, key=lambda s: (s.start_us, s.track, s.end_us, s.segment_id))
    last: dict[str, int] = {}
    result = []
    for label in ordered:
        if missing_caption(label.description):
            continue
        if not 0 <= label.start_us < label.end_us <= duration:
            raise ValueError("来源动作的区间超出原始 Episode")
        track = label.track
        index = 1
        while last.get(track, 0) > label.start_us:
            index += 1
            track = f"{label.track}-{index}"
        last[track] = label.end_us
        result.append(label if track == label.track else label.model_copy(update={"track": track}))
    return tuple(result)
