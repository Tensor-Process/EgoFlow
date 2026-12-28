"""Slice the selected skeleton and original sensor measurements on the same PTS map."""

from bisect import bisect_left
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from egoflow.connectors.errors import optional_module
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.annotations.layers import STATIC
from egoflow.datasets.contracts import Asset
from egoflow.datasets.frame_layers import read_layers
from egoflow.datasets.hand_overlay import presentation_times
from egoflow.datasets.previews import (
    draw_skeleton,
    encode_thumbnail,
    first_frame,
    prediction_joints,
)
from egoflow.persistence.annotation_assets import publish_file
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository
from egoflow.persistence.semantic_caption_tasks.inheritance import Inherited, Parent, clip_video


@dataclass(frozen=True)
class Source:
    parent: Parent
    times: list[int]
    rotation: int
    arrays: dict[str, Any]

    def interval(self, start: int, end: int) -> slice:
        first, stop = bisect_left(self.times, start), bisect_left(self.times, end)
        if first >= stop:
            raise ValueError("切片区间内没有视频帧")
        return slice(first, stop)


def prepare(parent: Parent) -> Source:
    pixels, rotation, *_ = first_frame(parent.video, 0)
    if pixels.shape[:2] != (parent.camera.image_height, parent.camera.image_width):
        raise ValueError("源视频分辨率与相机标定不一致")
    times = presentation_times(parent.video, parent.frames)
    if parent.hand_id and not parent.hands:
        raise ValueError("父快照缺少已选手部标注文件")
    return Source(
        parent,
        times,
        rotation,
        read_layers(parent.hands, parent.auxiliary, times) if parent.hands else {},
    )


def _save(settings: LocalStorageConfig, path: Path, data: dict[str, Any], native: bool) -> Asset:
    if native:
        h5py = optional_module("h5py", "trajectory")
        with h5py.File(path, "w") as out:
            out.attrs["schema"] = "egodex-native/1"
            out.attrs["source_sha256"] = data["egodex_source_sha256"].decode()
            for name, value in data.items():
                if name != "egodex_source_sha256":
                    out.create_dataset(name, data=value, track_times=False)
        return publish_file(settings, path, "application/x-hdf5")
    np = optional_module("numpy", "video")
    with path.open("wb") as handle:
        np.savez_compressed(handle, **data)
    return publish_file(settings, path, "application/x-npz")


def inherit(
    repository: SemanticCaptionTaskRepository, source: Source, part: dict[str, Any]
) -> Inherited:
    np = optional_module("numpy", "video")
    parent = source.parent
    camera = parent.camera
    video, count, duration = clip_video(repository.engine, part["video_stream_id"])
    pixels, rotation, *_ = first_frame(video, 0)
    if pixels.shape[:2] != (camera.image_height, camera.image_width) or rotation != source.rotation:
        raise ValueError("切片的像素坐标系已变化，无法直接继承相机标定")
    if not parent.hands:
        return Inherited(parent.calibration_id, None, None, None)
    block = source.interval(part["start_us"], part["end_us"])
    times = np.asarray(presentation_times(video, count), dtype=np.int64)
    original = np.asarray(source.times[block], dtype=np.int64)
    # Floor to integer microseconds in both time bases can differ by one microsecond.
    if (
        len(original) != count
        or not duration
        or duration <= times[-1]
        or np.any(np.abs((original - original[0]) - times) > 1)
    ):
        raise ValueError(f"{part['sample_name']} 无法逐帧对齐，已阻止错误继承")
    data = {
        name: value if name in STATIC else value[block] for name, value in source.arrays.items()
    }
    data.update(
        frame_index=np.arange(count, dtype=np.int64),
        timestamp_us=times,
        end_us=np.asarray(duration, dtype=np.int64),
        source_frame_index=np.arange(block.start, block.stop, dtype=np.int64),
        source_timestamp_us=original,
    )
    native = parent.hands.media_type == "application/x-hdf5"
    if native:
        xyz = data["camera_from_joint"][0, :, :, :3, 3]
        valid = data["valid"][0].copy()
        valid &= valid[:, 1:].any(axis=1, keepdims=True)
    else:
        xyz, valid = prediction_joints(data, 0)
    with TemporaryDirectory() as directory:
        artifact = _save(repository.settings, Path(directory) / "hands", data, native)
        thumb = None
        if (
            camera.model in {"PINHOLE", "KB4"}
            and draw_skeleton(
                pixels,
                xyz,
                valid,
                np.asarray(camera.camera_matrix.matrix_3x3),
                camera.distortion_coefficients or None,
            )
            == "drawn"
        ):
            image = Path(directory) / "hands.jpg"
            image.write_bytes(encode_thumbnail(pixels, rotation)[0])
            thumb = publish_file(repository.settings, image, "image/jpeg")
    return Inherited(parent.calibration_id, parent.hand_id, artifact, thumb)
