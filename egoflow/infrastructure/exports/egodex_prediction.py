"""Recover only the selected EgoHand revision, without re-running inference or updating it."""

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any

from egoflow.connectors.errors import optional_module
from egoflow.connectors.readers.egodex import HAND_NAMES
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.annotations.exporting import Media, Prediction, Row
from egoflow.datasets.frame_layers import read_layers
from egoflow.infrastructure.exports.common import task
from egoflow.infrastructure.exports.egodex_axes import AXIS_MAPPING, world_hands
from egoflow.operators.hand_pose import (
    LEGACY_PARSER_VERSION,
    PARSER_VERSION,
    HandPoseError,
    normalize_zip,
)

# A physical action may reference the same full-length legacy prediction hundreds of times.
# Only keep immutable, content-addressed arrays. Recheck both asset handles even on a hit.
_CACHE_LIMIT = 64 * 1024 * 1024
_cache: OrderedDict[tuple[str, ...], dict[str, Any]] = OrderedDict()
_lock = Lock()


def _size(data: dict[str, Any]) -> int:
    return sum(a.nbytes for a in data.values())


def _recover(source: Prediction) -> dict[str, Any]:
    np = optional_module("numpy", "video")
    if not source.raw or not source.job_id:
        raise ValueError("缺少已选标注对应的 EgoHand 原始结果，无法恢复关节旋转")
    key = source.raw.sha256, source.normalized.sha256, source.job_id, source.intrinsics_sha256
    with (
        verified_open(source.raw, reuse=True) as raw,
        verified_open(source.normalized, reuse=True) as normalized,
    ):
        with _lock:
            if key in _cache:
                _cache.move_to_end(key)
                return _cache[key]
        with np.load(normalized, allow_pickle=False) as old:
            result = normalize_zip(
                raw,
                job_id=source.job_id,
                intrinsics_sha256=source.intrinsics_sha256,
                timestamp_us=old["timestamp_us"].tolist(),
                end_us=int(old["end_us"]),
            ).arrays
            for field in (
                "frame_index",
                "joints_wrist_relative",
                "wrist_translation_camera",
                "prediction_present",
            ):
                if not np.array_equal(result[field], old[field]):
                    raise ValueError("EgoHand 原始结果与已选标注的帧或关节坐标不匹配")
    for a in result.values():
        a.setflags(write=False)
    size = _size(result)
    if size <= _CACHE_LIMIT:
        with _lock:
            while _cache and size + sum(map(_size, _cache.values())) > _CACHE_LIMIT:
                _cache.popitem(last=False)
            _cache[key] = result
    return result


def _legacy(media: Media, fields: dict[str, Any], times: Sequence[int]) -> None:
    np = optional_module("numpy", "video")
    source = media.prediction
    assert source and media.hands
    recovered = _recover(source)
    if "camera_from_joint" not in recovered:
        raise ValueError("EgoHand 原始结果缺少 hand_poses，无法恢复关节旋转")
    if media.hands == source.normalized:
        indices = np.arange(len(times))
        source_times = times
    else:
        with (
            verified_open(media.hands, reuse=True) as handle,
            np.load(handle, allow_pickle=False) as clip,
        ):
            indices = clip["source_frame_index"]
            source_times = clip["source_timestamp_us"]
    if (
        indices.shape != (len(times),)
        or indices.dtype.kind not in "iu"
        or np.any(indices < 0)
        or np.any(indices >= len(recovered["timestamp_us"]))
        or np.any(np.diff(indices.astype(np.int64)) != 1)
        or not np.array_equal(recovered["timestamp_us"][indices], source_times)
    ):
        raise ValueError("EgoHand 标注与原始结果的源帧不匹配")
    for name in ("joints_wrist_relative", "wrist_translation_camera", "prediction_present"):
        if not np.array_equal(recovered[name][indices], fields[name]):
            raise ValueError("EgoHand 片段与原始关节不匹配")
    for name in ("camera_from_joint", "rotation_valid"):
        fields[name] = recovered[name][indices]


@dataclass(frozen=True)
class ModelHands:
    camera: Any
    world: Any
    valid: Any


def model_hands(media: Media, times: Sequence[int]) -> ModelHands:
    np = optional_module("numpy", "video")
    source = media.prediction
    if not source or not media.hands or not media.auxiliary:
        raise ValueError("缺少已选 EgoHand 标注对应的源视频、标定或相机位姿")
    try:
        data = read_layers(media.hands, media.auxiliary, times)
        if source.parser == LEGACY_PARSER_VERSION:
            _legacy(media, data, times)
        elif source.parser != PARSER_VERSION:
            raise ValueError("不支持该版本的 EgoHand 骨骼")
        if "world_from_camera" not in data:
            raise ValueError("EgoDex 缺少逐帧相机位姿")
        if "rotation_valid" not in data or "camera_from_joint" not in data:
            raise ValueError("EgoHand 标注缺少 hand_poses，无法恢复关节旋转")
        soma = data["camera_from_joint"]
        camera = data["world_from_camera"]
        valid = data["geometry_valid"]
        shape = (len(times), 2, 25)
        if (
            soma.shape != (*shape, 4, 4)
            or valid.shape != shape
            or valid.dtype.kind != "b"
            or data["rotation_valid"].shape != shape
            or not data["rotation_valid"].all()
            or not data["prediction_present"].all()
            or data["imputed"].any()
        ):
            raise ValueError("EgoDex 需要每帧完整的双手关节坐标和旋转，无法使用缺失或插补的结果")
        xyz = data["joints_wrist_relative"] + data["wrist_translation_camera"][:, :, None]
        if not np.array_equal(xyz, soma[..., :3, 3]):
            raise ValueError("EgoHand 关节变换与已选坐标不匹配")
        # A rejected video frame may still have a complete prediction. Keep the
        # original timeline and its QC mask, but never fill gaps or invent scores.
        qc = data["source_frame_valid"]
        if qc.shape != (len(times),) or not np.array_equal(
            valid, np.broadcast_to(qc[:, None, None], shape)
        ):
            raise ValueError("EgoHand 关节有效性与源帧质检不一致")
        return ModelHands(camera, world_hands(camera, soma), valid)
    except (HandPoseError, KeyError, IndexError) as exc:
        raise ValueError("EgoHand 旋转或帧索引缺失，或原始结果与任务不一致") from exc


def write_model(path: Path, row: Row, hands: ModelHands) -> dict[str, Any]:
    h5 = optional_module("h5py", "trajectory")
    np = optional_module("numpy", "video")
    media = row.member.media
    source = media.prediction
    assert source and media.camera
    window = slice(row.first, row.stop)
    valid = hands.valid[window]
    provenance = dict(
        hand_source="EgoHand",
        axis_mapping=AXIS_MAPPING,
        normalization=source.parser,
        normalized_sha256=source.normalized.sha256,
        invalid_frames=int((~valid.all(axis=(1, 2))).sum()),
    )
    if source.parser == LEGACY_PARSER_VERSION and source.raw:
        provenance["raw_sha256"] = source.raw.sha256
    arrays = {
        "camera/intrinsic": media.camera.camera_matrix.matrix_3x3,
        "transforms/camera": hands.camera[window],
        "egoflow/geometry_valid": valid,
        **{
            f"transforms/{name}": hands.world[window, i // 25, i % 25]
            for i, name in enumerate(HAND_NAMES)
        },
    }
    with h5.File(path, "w") as dst:
        dst.attrs.update(llm_type="simple", llm_description=task(row))
        for key, array in arrays.items():
            dst[key] = array
        dst["egoflow"].attrs.update(provenance)
    with h5.File(path, "r") as check:
        if check.attrs["llm_description"] != task(row) or any(
            not np.array_equal(check[key][:], array) for key, array in arrays.items()
        ):
            raise ValueError("EgoDex 模型骨骼或相机数据读回失败")
    return provenance
