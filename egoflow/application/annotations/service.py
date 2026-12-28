"""Orchestrate immutable annotation reads and edits without importing storage."""

from uuid import uuid4

from egoflow.datasets.annotations.model import EpisodePreview, SaveEdits, SaveResult
from egoflow.datasets.annotations.ports import AnnotationStore
from egoflow.datasets.annotations.timeline import apply_patch, summarize


def preview(
    store: AnnotationStore,
    dataset: str,
    snapshot: str,
    item: str,
    start_us: int = 0,
    end_us: int | None = None,
    candidate_task_id: str | None = None,
) -> EpisodePreview:
    source = store.preview(dataset, snapshot, item, candidate_task_id)
    state = source.state
    duration = state.scope.duration_us
    stop = duration if end_us is None else end_us
    if not 0 <= start_us < stop <= duration:
        raise ValueError("无效的时间窗口")
    summary = summarize(state.segments, duration)
    path = f"/api/datasets/{dataset}/versions/{source.version_no}/samples/{item}"
    return EpisodePreview(
        **state.model_dump(exclude={"segments"}),
        segments=tuple(s for s in state.segments if s.start_us < stop and s.end_us > start_us),
        gaps=tuple(g for g in summary.gaps if g.start_us < stop and g.end_us > start_us),
        segment_count=len(state.segments),
        covered_us=summary.covered_us,
        duration_us=duration,
        needs_review_count=summary.needs_review_count,
        gap_count=len(summary.gaps),
        snapshot_id=snapshot,
        item_id=item,
        sample_name=source.sample_name,
        hand_id=source.hand_id,
        calibration_id=source.calibration_id,
        video_url=path + "/video",
        hands_url=f"{path}/hands?snapshot_id={snapshot}" if source.hand_id else None,
    )


def save(store: AnnotationStore, dataset: str, command: SaveEdits) -> SaveResult:
    base = store.load_for_edit(dataset, command.snapshot_id, command.item_id)
    plan = apply_patch(base, command, lambda: str(uuid4()))
    return store.commit(dataset, command, base, plan)
