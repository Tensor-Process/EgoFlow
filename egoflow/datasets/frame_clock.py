"""Presentation timestamps keyed by verified video content and track, in microseconds."""

from collections import OrderedDict
from threading import Lock
from typing import BinaryIO

from egoflow.connectors.errors import optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.contracts import Asset
from egoflow.datasets.preview_contracts import GalleryError

type Clock = tuple[int, ...]
type ClockKey = tuple[str, int | None]


class FrameIndex:
    """Bound total timestamps rather than video count. Readers share immutable tuples."""

    def __init__(self, capacity: int = 1_000_000):
        self.capacity = capacity
        self._size = 0
        self._clocks: OrderedDict[ClockKey, Clock] = OrderedDict()
        self._lock = Lock()

    def get(self, key: ClockKey) -> Clock | None:
        with self._lock:
            clock = self._clocks.get(key)
            if clock is not None:
                self._clocks.move_to_end(key)
            return clock

    def put(self, key: ClockKey, clock: Clock) -> None:
        if len(clock) > self.capacity:
            return
        with self._lock:
            self._size -= len(self._clocks.pop(key, ()))
            self._clocks[key] = clock
            self._size += len(clock)
            while self._size > self.capacity:
                self._size -= len(self._clocks.popitem(last=False)[1])


_index = FrameIndex()


def _scan(handle: BinaryIO, track: int | None) -> Clock:
    av = optional_module("av", "video")
    with av.open(handle, mode="r") as video:
        stream = next((v for v in video.streams.video if track is None or v.index == track), None)
        if stream is None:
            raise GalleryError("INVALID_TIMELINE", "找不到所选视频轨道")
        ticks = sorted(p.pts for p in video.demux(stream) if p.pts is not None)
        if not ticks or not stream.time_base:
            raise GalleryError("INVALID_TIMELINE", "视频缺少有效时间戳")
        scale = stream.time_base * 1_000_000
        times = tuple(int((t - ticks[0]) * scale) for t in ticks)
        if any(a >= b for a, b in zip(times, times[1:], strict=False)):
            raise GalleryError("INVALID_TIMELINE", "视频帧时间戳必须严格递增")
        return times


def frame_clock(asset: Asset, count: int | None, track: int | None = None) -> Clock:
    key = (asset.sha256, track)
    # Re-open even on index hits: a missing or replaced file must fail every read.
    with verified_open(asset, reuse=True) as handle:
        times = _index.get(key)
        if times is None:
            times = _scan(handle, track)
            _index.put(key, times)
        if count is not None and len(times) != count:
            raise GalleryError("INVALID_TIMELINE", "视频时间戳与手部帧数不匹配")
        return times
