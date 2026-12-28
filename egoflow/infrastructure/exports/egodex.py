"""EgoDex-compatible, frame-matched MP4 and world-space transforms."""

from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from egoflow.application.exports.planning import Plan
from egoflow.connectors.errors import optional_module
from egoflow.connectors.readers.egodex import HAND_NAMES, description_key, geometry_mask
from egoflow.connectors.readers.hdf5 import local_dataset, probe_hdf5
from egoflow.connectors.storage.local import verified_open
from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.exporting import Media, Row, TrainingPlan
from egoflow.datasets.exports.contracts import Descriptor, Issue, Resolved, SpecV2, Target
from egoflow.infrastructure.exports.common import External, task, video, windows
from egoflow.infrastructure.exports.egodex_prediction import model_hands, write_model


def language(src: Any, dst: Any, row: Row) -> None:
    attrs = src.attrs
    text = task(row)
    key = description_key(attrs)
    direction = str(attrs.get("which_llm_description", ""))
    if (
        not row.action
        and key in ("llm_description", "llm_description2")
        and direction in ("1", "2")
        and attrs[key] == text
        and all(
            isinstance(attrs.get(k), str) and attrs[k].strip()
            for k in ("llm_description", "llm_description2")
        )
    ):
        dst.attrs.update(
            llm_type="reversible",
            llm_description=attrs["llm_description"],
            llm_description2=attrs["llm_description2"],
            which_llm_description=direction,
        )
    else:
        dst.attrs.update(llm_type="simple", llm_description=text)


def write_poses(path: Path, row: Row) -> None:
    np = optional_module("numpy", "video")
    h5 = optional_module("h5py", "trajectory")
    original = row.member.media.original_hdf5
    camera = row.member.media.camera
    assert original and camera
    length = row.stop - row.first
    with verified_open(original, reuse=True) as handle, h5.File(handle, "r") as src:
        with h5.File(path, "w") as dst:
            language(src, dst, row)
            dst["camera/intrinsic"] = camera.camera_matrix.matrix_3x3
            mask = geometry_mask(src, len(local_dataset(src, "transforms/camera")))
            if mask is not None:
                dst["egoflow/geometry_valid"] = mask[row.first : row.stop]
            for group in ("transforms", "confidences"):
                for field in src.get(group, {}):
                    key = f"{group}/{field}"
                    data = local_dataset(src, key)
                    target = dst.create_dataset(key, (length, *data.shape[1:]), dtype=data.dtype)
                    for start in range(0, length, 256):
                        stop = min(start + 256, length)
                        target[start:stop] = data[row.first + start : row.first + stop]
        with h5.File(path, "r") as check:
            label = description_key(check.attrs)
            if (
                not label
                or check.attrs[label] != task(row)
                or not np.array_equal(check["camera/intrinsic"][:], camera.camera_matrix.matrix_3x3)
            ):
                raise ValueError("EgoDex 语言或内参读回失败")
            for group in ("transforms", "confidences"):
                for field in src.get(group, {}):
                    name = f"{group}/{field}"
                    original_data = local_dataset(src, name)
                    saved = check[name]
                    if len(saved) != length or any(
                        not np.array_equal(saved[i], original_data[row.first + i], equal_nan=True)
                        for i in (0, length - 1)
                    ):
                        raise ValueError("EgoDex 关节变换或置信度读回失败")


class EgoDex(External):
    implementation = "egodex/2"
    uniform = False
    mapping = {
        "transforms": (
            "World-from-joint and world-from-camera matrices. EgoHand supplies hands only."
        ),
        "egoflow/geometry_valid": (
            "EgoHand QC mask [frame, left/right, SOMA-25 joint], no confidence scores"
        ),
        "intrinsic": "Selected pinhole calibration in pixels",
    }
    packages = (*External.packages, "h5py")
    descriptor = Descriptor(
        target=Target(id="egodex", version="apple-layout/1"),
        label="EgoDex",
        files="MP4 + HDF5",
        video="每条样本独立视频",
        required=("video", "hands", "semantics", "camera"),
        partitioned=True,
        locations={
            "video": "任务目录中的 MP4",
            "hands": "transforms/<joint>",
            "semantics": "HDF5 语言属性",
            "camera": "camera/intrinsic 与 transforms/camera",
        },
        paths=("<task>/0.mp4", "<task>/0.hdf5"),
    )

    def inspect(self, dataset: TrainingPlan, spec: SpecV2) -> tuple[Resolved, list[Issue]]:
        result, issues = super().inspect(dataset, spec)
        if any(row.member.media.prediction for row in dataset.rows):
            result = result.model_copy(
                update={
                    "notes": (
                        "EgoHand 样本仅含双手 50 个关节和相机，保留质检标记，不含上身和置信度。",
                    )
                }
            )
        return result, issues

    def check(self, media: Media, times: Sequence[int], spec: SpecV2, fps: int) -> None:
        if fps != 30:
            raise ValueError("EgoDex 需要 30 帧/秒的视频")
        if media.prediction:
            model_hands(media, times)
            return
        original = media.original_hdf5
        if not original or not media.hands or media.auxiliary != media.hands:
            raise ValueError("缺少与已选手部标注同源的关节旋转和世界坐标变换")
        h5 = optional_module("h5py", "trajectory")
        with verified_open(media.hands, reuse=True) as handle, h5.File(handle, "r") as data:
            if data.attrs.get("source_sha256") != original.sha256:
                raise ValueError("原始轨迹摘要与已选标注不一致")
        info = probe_hdf5(original, video_frames=len(times))
        if not set(HAND_NAMES).issubset(info.transform_names):
            raise ValueError("原始 HDF5 缺少完整双手的关节变换")
        if info.confidence_names and not {"leftHand", "rightHand"}.issubset(info.confidence_names):
            raise ValueError("原始置信度缺少双腕数据")

    def write_dataset(self, plan: Plan, root: Path) -> list[dict[str, Any]]:
        locations = []
        counts: Counter[tuple[str, str]] = Counter()
        previous = None
        hands = None
        for _, row, decoder in windows(plan):
            folder = "task-" + content_digest(task(row))[:16]
            key = row.partition, folder
            index = counts[key]
            counts[key] += 1
            path = root / row.partition / folder / str(index)
            video(path.with_suffix(".mp4"), plan, row, decoder)
            media = row.member.media
            location: dict[str, Any] = dict(folder=folder, index=index)
            if media.prediction:
                if media != previous or hands is None:
                    hands = model_hands(media, plan.dataset.times[row.member.source.stream])
                    previous = media
                location.update(write_model(path.with_suffix(".hdf5"), row, hands))
            else:
                write_poses(path.with_suffix(".hdf5"), row)
            locations.append(location)
        return locations
