"""Read a bounded window of original measurements on a logical action clock."""

from typing import Any

from egoflow.connectors.errors import optional_module
from egoflow.connectors.readers.hdf5 import local_dataset
from egoflow.connectors.storage.local import verified_open
from egoflow.core.contracts import Contract
from egoflow.datasets.annotations.layers import SENSORS, STATIC
from egoflow.datasets.annotations.splitting import FrameSource
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.frame_clock import Clock, frame_clock


class Frames(Contract):
    camera: CameraIntrinsics | None
    frame_index: list[int]
    timestamp_us: list[int]
    source_frame_index: list[int]
    source_timestamp_us: list[int]
    confidence_names: list[str]
    confidences: list[list[float | None]] | None
    world_from_camera: list[list[list[float | None]]] | None
    next_frame: int | None


def _measurements(asset: Asset, window: slice, pts: Clock) -> dict[str, Any]:
    np = optional_module("numpy", "video")

    def extract(data: Any, hdf: bool) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name in ("timestamp_us", *sorted(SENSORS - {"egodex_source_sha256"})):
            if name not in data:
                continue
            series = local_dataset(data, name) if hdf else data[name]
            if name in STATIC:
                out[name] = [
                    v.decode("utf-8") if isinstance(v, bytes) else str(v) for v in series[:]
                ]
                continue
            if len(series) != len(pts):
                raise ValueError("父任务传感器数据与视频帧数不一致")
            values = series[window]
            if name == "timestamp_us":
                if not np.array_equal(values, pts[window]):
                    raise ValueError("父任务传感器时间戳与视频不一致")
            else:
                out[name] = np.where(np.isfinite(values), values, None).tolist()
        return out

    with verified_open(asset, reuse=True) as handle:
        if asset.media_type == "application/x-hdf5":
            h5py = optional_module("h5py", "trajectory")
            with h5py.File(handle, "r") as data:
                return extract(data, True)
        with np.load(handle, allow_pickle=False) as data:
            return extract(data, False)


def read(source: FrameSource, offset: int, limit: int) -> Frames:
    pts = frame_clock(source.video, source.count, source.track)
    if not 0 <= source.first < source.stop <= len(pts) or pts[source.first] != source.origin:
        raise ValueError("源视频帧与拆分时的映射不一致")
    first = source.first + offset
    if first >= source.stop:
        raise ValueError("请求超出动作帧范围")
    stop = min(source.stop, first + limit)
    window = slice(first, stop)
    data = _measurements(source.auxiliary, window, pts) if source.auxiliary else {}
    return Frames(
        camera=source.camera,
        frame_index=list(range(offset, stop - source.first)),
        timestamp_us=[p - source.origin for p in pts[window]],
        source_frame_index=list(range(first, stop)),
        source_timestamp_us=list(pts[window]),
        confidence_names=data.get("confidence_names", []),
        confidences=data.get("confidences"),
        world_from_camera=data.get("world_from_camera"),
        next_frame=stop - source.first if stop < source.stop else None,
    )
