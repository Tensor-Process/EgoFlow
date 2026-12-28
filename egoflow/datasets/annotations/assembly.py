"""Translate window evidence into one proposal on an episode-local clock."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from egoflow.core.captioning import CaptionNormalization, CaptionTask
from egoflow.datasets.annotations.model import AnnotationState, Segment
from egoflow.datasets.annotations.timeline import MANUAL_POLICY, validate_tracks

POLICY: Literal["overlap-midpoint/2"] = "overlap-midpoint/2"
Decision = Literal["keep", "adopt", "skip"]


@dataclass(frozen=True)
class Window:
    id: str
    normalization_id: str
    start_us: int
    end_us: int
    result: CaptionNormalization
    task: CaptionTask = "full"


@dataclass(frozen=True)
class Evidence:
    window_id: str
    normalization_id: str
    source_position: int | None
    revision_id: str | None
    reason_code: str


@dataclass(frozen=True)
class CaptionInput:
    item_id: str
    scope_id: str
    base: AnnotationState
    overview_protected: bool
    layers: tuple[str, ...]
    windows: tuple[Window, ...]
    previous_policy: str | None = None


@dataclass(frozen=True)
class Proposal:
    segments: tuple[Segment, ...]
    overview: str | None
    segment_decision: Decision
    overview_decision: Decision
    evidence: tuple[Evidence, ...]
    issues: tuple[str, ...]


def assemble(sample: CaptionInput, new_id: Callable[[], str]) -> Proposal:
    base = sample.base
    scope = base.scope
    # A separate whole-video overview overlaps every action window. It must never
    # participate in the midpoint calculation, even if it was served from cache.
    windows = tuple(w for w in sample.windows if w.task != "overview")
    evidence: list[Evidence] = []
    issues: list[str] = []
    candidates: list[Segment] = []
    cursor = scope.start_us
    reuse = {
        (s.start_us, s.end_us, s.description, s.review_state): s
        for s in base.segments
        if s.origin == "model" and s.track == "main"
    }
    overview = None
    action_index = 0
    for w in sample.windows:
        if w.result.overview:
            evidence.append(Evidence(w.id, w.normalization_id, None, None, "overview"))
            if w.start_us == scope.start_us and w.end_us == scope.end_us:
                overview = w.result.overview.strip() or None
        issues.extend(f"{w.id}/{issue}" for issue in w.result.issues)
        if w.task == "overview" or "segments" not in sample.layers:
            continue
        i = action_index
        action_index += 1
        # Window timestamps already include their offset from the first video PTS.
        left = max(scope.start_us, w.start_us)
        right = min(scope.end_us, w.end_us)
        if i:
            left = max(left, (windows[i - 1].end_us + w.start_us) // 2)
        if i + 1 < len(windows):
            right = min(right, (w.end_us + windows[i + 1].start_us) // 2)
        for action in sorted(w.result.segments, key=lambda s: (s.source_start_us, s.position)):
            a = max(cursor, left, action.source_start_us)
            b = min(right, action.source_end_us)
            description = action.description.strip()
            if b <= a or not description:
                evidence.append(
                    Evidence(w.id, w.normalization_id, action.position, None, "excluded")
                )
                continue
            clipped = (a, b) != (action.source_start_us, action.source_end_us)
            cursor = b
            a -= scope.start_us
            b -= scope.start_us
            review: Literal["needs_review", "unreviewed"] = (
                "needs_review" if clipped else "unreviewed"
            )
            segment = reuse.get((a, b, description, review))
            if segment is None:
                segment = Segment(
                    segment_id=new_id(),
                    revision_id=new_id(),
                    track="main",
                    start_us=a,
                    end_us=b,
                    description=description,
                    review_state=review,
                    origin="model",
                )
            candidates.append(segment)
            evidence.append(
                Evidence(
                    w.id,
                    w.normalization_id,
                    action.position,
                    segment.revision_id,
                    "trimmed" if clipped else "accepted",
                )
            )
    segment_decision: Decision = "keep"
    overview_decision: Decision = "keep"
    ordered = validate_tracks(candidates, scope.duration_us)
    if "segments" in sample.layers:
        if not ordered:
            segment_decision = "skip"
            issues.append("NO_ACTIONS")
        elif base.segment_set_id and (
            sample.previous_policy == MANUAL_POLICY
            or not base.segments
            or any(s.origin != "model" or s.track != "main" for s in base.segments)
        ):
            segment_decision = "skip"
            issues.append("PROTECTED_SEGMENTS")
        else:
            segment_decision = "adopt"
    if "semantic" in sample.layers:
        if not overview or sample.overview_protected:
            overview_decision = "skip"
            issues.append(
                "PROTECTED_DESCRIPTION" if sample.overview_protected else "NO_FULL_OVERVIEW"
            )
        else:
            overview_decision = "adopt"
    else:
        overview = None
    return Proposal(
        ordered, overview, segment_decision, overview_decision, tuple(evidence), tuple(issues)
    )
