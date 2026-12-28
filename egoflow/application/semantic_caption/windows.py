"""Dense action windows and an explicitly frame-bounded whole-video overview."""

import math
from decimal import ROUND_FLOOR, Decimal

from egoflow.core.captioning import CaptionSampling


def overview_sampling(duration_us: int, sampling: CaptionSampling) -> CaptionSampling:
    """Sample uniformly across the entire scope within the worker's frame budget."""
    if duration_us < 100_000:
        raise ValueError("video must be at least 0.1 seconds")
    seconds = duration_us / 1_000_000
    if seconds * sampling.target_fps <= sampling.max_frames:
        return sampling
    # The worker rounds up to an even frame count. Avoid rounding to max_frames + 2.
    fps = math.nextafter(sampling.max_frames / seconds, 0.0)
    return CaptionSampling(target_fps=fps, max_frames=sampling.max_frames)


def plan_windows(
    duration_us: int, sampling: CaptionSampling, overlap_us: int
) -> list[tuple[int, int]]:
    capacity = int(
        (
            Decimal(sampling.max_frames) / Decimal(str(sampling.target_fps)) * 1_000_000
        ).to_integral_value(rounding=ROUND_FLOOR)
    )
    if duration_us < 100000 or capacity < 100000 or not 0 <= overlap_us < capacity:
        raise ValueError("invalid duration, sampling capacity or window overlap")
    windows: list[tuple[int, int]] = []
    start = 0
    while start < duration_us:
        if len(windows) >= 100000:
            raise ValueError("too many caption windows")
        end = min(start + capacity, duration_us)
        if end - start < 100000:
            # Absorb a tiny final tail into the preceding overlap, without exceeding capacity.
            start = max(0, end - capacity)
        windows.append((start, end))
        if end == duration_us:
            break
        start = end - overlap_us
    return windows
