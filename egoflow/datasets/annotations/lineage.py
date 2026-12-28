"""A sample's identity is independent of its current annotations and local video clock."""

from bisect import bisect_left
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, kw_only=True)
class FrameRange:
    first: int
    stop: int
    origin_us: int


@dataclass(frozen=True, kw_only=True)
class TimeRange:
    start_us: int
    end_us: int

    def frames(self, times: Sequence[int]) -> FrameRange | None:
        """Select display frames on [start, end), including irregular frame clocks."""
        first = bisect_left(times, self.start_us)
        stop = bisect_left(times, self.end_us)
        if first >= stop:
            return None
        return FrameRange(first=first, stop=stop, origin_us=times[first])

    def relative_to(self, parent: "TimeRange") -> "TimeRange":
        """Lift a clip-local interval into the enclosing task's clock."""
        start = parent.start_us + self.start_us
        end = min(parent.start_us + self.end_us, parent.end_us)
        if end <= start:
            raise ValueError("动作区间超出来源任务范围")
        return TimeRange(start_us=start, end_us=end)


@dataclass(frozen=True, kw_only=True)
class SampleRef:
    snapshot: str
    item: str
    stream: str
    segment_set: str | None
    instruction_id: str | None
    instruction: str | None


@dataclass(frozen=True, kw_only=True)
class PhysicalClip:
    id: str
    parent: SampleRef
    interval: TimeRange
    description: str
    needs_review: bool


@dataclass(frozen=True, kw_only=True)
class Lineage:
    # A logical action can itself be bound to a physical clip.
    storage: Literal["original", "physical", "logical"]
    root: SampleRef
    clip_range: TimeRange | None

    @property
    def unit(self) -> Literal["episode", "segment"]:
        return "episode" if self.storage == "original" else "segment"


def trace(source: SampleRef, *, logical: bool, clips: Mapping[str, PhysicalClip]) -> Lineage:
    """Follow immutable task inputs, including nested pre-interval physical cuts."""
    current = source
    interval = None
    seen = {current.stream}
    while clip := clips.get(current.stream):
        if clip.parent.stream in seen:
            raise ValueError("历史切片来源存在循环")
        seen.add(clip.parent.stream)
        interval = clip.interval if interval is None else interval.relative_to(clip.interval)
        current = clip.parent
    return Lineage(
        storage="logical" if logical else ("physical" if interval else "original"),
        root=current,
        clip_range=interval,
    )
