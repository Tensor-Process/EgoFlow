"""只读 EgoDex 数值字段；不从样本下标推断视频同步或坐标语义。"""

import json
import math
from collections.abc import Generator
from dataclasses import dataclass
from typing import Any

from pydantic import JsonValue

from egoflow.connectors.errors import ReadError, optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.calibration_contracts import CameraMatrix
from egoflow.datasets.contracts import Asset, FieldSpec, Hdf5Locator, Recording, Stream
from egoflow.datasets.reading import Selection, TrajectoryBatch, validate_batch, validate_selection

# name 是原始数据集键；左右手各自保留可选置信度，不合并成一个不明确的值。
POSE_PATHS = ("camera", "leftHand", "rightHand")


@dataclass(frozen=True)
class PoseInfo:
    name: str
    path: str
    field: FieldSpec
    sample_count: int
    confidence_path: str | None


@dataclass(frozen=True)
class Hdf5Info:
    poses: tuple[PoseInfo, ...]
    attributes: JsonValue
    intrinsic: JsonValue
    transform_names: tuple[str, ...]
    confidence_names: tuple[str, ...]


def local_dataset(file: Any, path: str) -> Any:
    """拒绝软/外部链接、虚拟或外部数据，避免数据超出已固定哈希的资产。"""
    h5py = optional_module("h5py", "trajectory")
    current = file
    for part in path.strip("/").split("/"):
        if not isinstance(current, h5py.Group) or not isinstance(
            current.get(part, getlink=True), h5py.HardLink
        ):
            raise ReadError("HDF5_LINK_UNSUPPORTED", path)
        current = current[part]
    if not isinstance(current, h5py.Dataset):
        raise ReadError("HDF5_DATASET_REQUIRED", path)
    if current.is_virtual or current.external:
        raise ReadError("HDF5_EXTERNAL_DATA_UNSUPPORTED", path)
    return current


def _numeric(dataset: Any, path: str) -> None:
    """本原型只读有限形状的实数/整数值，不接受复数、字符串或对象数组。"""
    if dataset.dtype.kind not in "iuf" or dataset.dtype.itemsize > 8 or dataset.ndim < 1:
        raise ReadError("HDF5_DTYPE_UNSUPPORTED", path)
    if any(size <= 0 for size in dataset.shape[1:]):
        raise ReadError("HDF5_SHAPE_UNSUPPORTED", path)


def _float_value(value: Any) -> float:
    """运行时契约使用 float64；整数不能精确表示时阻断，避免悄悄改动来源值。"""
    result = float(value)
    kind = getattr(getattr(value, "dtype", None), "kind", None)
    if (isinstance(value, int) or kind in ("i", "u")) and int(value) != int(result):
        raise ReadError(
            "NUMERIC_PRECISION_LOSS", "integer cannot be represented exactly as float64"
        )
    return result


def _json_value(value: Any) -> JsonValue:
    """保留来源属性值；bytes 显式 UTF-8 解码，非 JSON 属性直接报错而非丢弃。"""
    if isinstance(value, bytes):
        return value.decode("utf-8")
    if isinstance(value, (str, bool, int)) or value is None:
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ReadError("HDF5_ATTRIBUTE_UNSUPPORTED", "non-finite metadata")
        return value
    if hasattr(value, "tolist"):
        return _json_value(value.tolist())
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    raise ReadError("HDF5_ATTRIBUTE_UNSUPPORTED", type(value).__name__)


def _check_egodex(file: Any, frames: int, intrinsic: JsonValue) -> None:
    """工作台导入前按解码帧数检查整个骨架。通用探测仍允许缺失模态。"""
    if intrinsic is None:
        raise ReadError("EGODEX_FIELD_MISSING", "缺少 /camera/intrinsic")
    try:
        CameraMatrix.model_validate({"matrix_3x3": intrinsic})
    except ValueError as exc:
        raise ReadError(
            "EGODEX_INTRINSIC_INVALID",
            "/camera/intrinsic 应为有限的 3×3 内参矩阵，焦距为正、无倾斜，末行为 [0, 0, 1]",
        ) from exc
    for name in POSE_PATHS:
        if f"/transforms/{name}" not in file:
            raise ReadError("EGODEX_FIELD_MISSING", f"缺少 /transforms/{name}")
    for group, shape in (("transforms", (frames, 4, 4)), ("confidences", (frames,))):
        for name in file.get(group, {}):
            path = f"/{group}/{name}"
            data = local_dataset(file, path)
            _numeric(data, path)
            if data.shape != shape:
                raise ReadError(
                    "EGODEX_SHAPE_MISMATCH",
                    f"{path} 形状为 {data.shape}，视频共 {frames} 帧，期望 {shape}",
                )
            if group == "confidences":
                if name not in file["transforms"]:
                    raise ReadError("EGODEX_FIELD_MISSING", f"{path} 缺少对应的 /transforms/{name}")
                for start in range(0, frames, 8192):
                    values = data[start : start + 8192]
                    if not ((values >= 0) & (values <= 1)).all():
                        raise ReadError("EGODEX_CONFIDENCE_INVALID", f"{path} 置信度应在 [0, 1] 内")


def probe_hdf5(asset: Asset, *, video_frames: int | None = None) -> Hdf5Info:
    """传入视频帧数时检查完整 EgoDex 结构，保留原生关节索引，不加载整段轨迹。"""
    h5py = optional_module("h5py", "trajectory")
    try:
        with verified_open(asset) as handle, h5py.File(handle, "r") as file:
            # 先验证父组，防止对嵌套路径做存在性检查时跟随悬空/外部链接后误报缺失。
            for group_name in ("camera", "transforms", "confidences"):
                link = file.get(group_name, getlink=True)
                if link is not None and (
                    not isinstance(link, h5py.HardLink)
                    or not isinstance(file[group_name], h5py.Group)
                ):
                    raise ReadError("HDF5_GROUP_UNSUPPORTED", group_name)
            attributes = {str(key): _json_value(value) for key, value in file.attrs.items()}
            if len(json.dumps(attributes).encode("utf-8")) > 1024 * 1024:
                raise ReadError("HDF5_METADATA_TOO_LARGE", asset.uri)
            intrinsic: JsonValue = None
            if "/camera/intrinsic" in file:
                dataset = local_dataset(file, "/camera/intrinsic")
                if dataset.shape != (3, 3) or dataset.dtype.kind not in "iuf":
                    raise ReadError("HDF5_SHAPE_UNSUPPORTED", "/camera/intrinsic")
                try:
                    intrinsic = _json_value(dataset[()])
                except ReadError as exc:
                    raise ReadError(
                        "EGODEX_INTRINSIC_INVALID", "/camera/intrinsic 含非有限值"
                    ) from exc
            if video_frames is not None:
                _check_egodex(file, video_frames, intrinsic)
            poses: list[PoseInfo] = []
            for name in POSE_PATHS:
                path = f"/transforms/{name}"
                if path not in file:
                    continue
                dataset = local_dataset(file, path)
                _numeric(dataset, path)
                if dataset.shape[1:] != (4, 4):
                    raise ReadError("HDF5_SHAPE_UNSUPPORTED", f"{path}: expected (N,4,4)")
                candidate_path = f"/confidences/{name}"
                confidence_path: str | None = None
                if candidate_path in file:
                    confidence = local_dataset(file, candidate_path)
                    _numeric(confidence, candidate_path)
                    if confidence.shape != (dataset.shape[0],):
                        raise ReadError("CONFIDENCE_SHAPE_MISMATCH", candidate_path)
                    confidence_path = candidate_path
                poses.append(
                    PoseInfo(
                        name=name,
                        path=path,
                        field=FieldSpec(
                            name="transform", dtype=str(dataset.dtype), sample_shape=(4, 4)
                        ),
                        sample_count=int(dataset.shape[0]),
                        confidence_path=confidence_path,
                    )
                )
            return Hdf5Info(
                poses=tuple(poses),
                attributes=attributes,
                intrinsic=intrinsic,
                transform_names=tuple(sorted(file.get("transforms", {}))),
                confidence_names=tuple(sorted(file.get("confidences", {}))),
            )
    except ReadError:
        raise
    except Exception as exc:
        raise ReadError("HDF5_PROBE_FAILED", f"{asset.uri}: {exc}") from exc


def iter_trajectory(
    asset: Asset, recording: Recording, stream: Stream, selection: Selection
) -> Generator[TrajectoryBatch, None, None]:
    """按预算切 HDF5 hyperslab，保留原始 NaN/置信度；未知时钟只支持全流分批读取。"""
    validate_selection(selection, recording, stream)
    if not isinstance(stream.locator, Hdf5Locator) or stream.asset_id != asset.id:
        raise ReadError("STREAM_MISMATCH", stream.name)
    # 目前的 HDF5 locator 没有时间戳字段，不能接受调用方编造的 clock mapping。
    if stream.time.mapping is not None or selection.interval is not None:
        raise ReadError("HDF5_CLOCK_UNSUPPORTED", stream.name)
    h5py = optional_module("h5py", "trajectory")
    names = selection.fields or tuple(field.name for field in stream.fields)
    descriptors = {field.name: field for field in stream.fields}
    locations = {field.name: field.path for field in stream.locator.fields}
    width = sum(math.prod(descriptors[name].sample_shape) for name in names)
    confidence_path = stream.locator.confidence_path
    has_confidence = confidence_path is not None
    # 与 TrajectoryBatch.summary 的逻辑数值预算保持一致，不将 Python 对象大小冒充 RSS。
    row_bytes = width * 8 + len(names) + 24 + (8 if has_confidence else 0)
    chunk_rows = min(selection.max_samples, selection.max_bytes // row_bytes)
    if chunk_rows < 1:
        raise ReadError("BUDGET_TOO_SMALL", "one trajectory sample exceeds max_bytes")
    try:
        with verified_open(asset) as handle, h5py.File(handle, "r") as file:
            datasets = [local_dataset(file, locations[name]) for name in names]
            count = int(datasets[0].shape[0])
            for name, dataset in zip(names, datasets, strict=True):
                _numeric(dataset, locations[name])
                expected = descriptors[name]
                if (
                    dataset.shape != (count, *expected.sample_shape)
                    or str(dataset.dtype) != expected.dtype
                    or (stream.sample_count is not None and count != stream.sample_count)
                ):
                    raise ReadError("HDF5_SCHEMA_CHANGED", locations[name])
            confidence = (
                local_dataset(file, confidence_path) if confidence_path is not None else None
            )
            if confidence is not None:
                _numeric(confidence, str(stream.locator.confidence_path))
                if confidence.shape != (count,):
                    raise ReadError("CONFIDENCE_SHAPE_MISMATCH", stream.name)
            for start in range(0, count, chunk_rows):
                end = min(start + chunk_rows, count)
                columns = [dataset[start:end] for dataset in datasets]
                values: list[tuple[float, ...]] = []
                masks: list[tuple[bool, ...]] = []
                for offset in range(end - start):
                    row = [
                        tuple(_float_value(value) for value in column[offset].flat)
                        for column in columns
                    ]
                    values.append(tuple(value for field in row for value in field))
                    masks.append(
                        tuple(all(math.isfinite(value) for value in field) for field in row)
                    )
                batch = TrajectoryBatch(
                    selection=selection,
                    fields=names,
                    time_base=stream.time.time_base,
                    native_ticks=(None,) * (end - start),
                    recording_times_us=(None,) * (end - start),
                    sample_indices=tuple(range(start, end)),
                    values=tuple(values),
                    valid_mask=tuple(masks),
                    confidence=tuple(_float_value(value) for value in confidence[start:end])
                    if confidence is not None
                    else None,
                )
                validate_batch(selection, recording, stream, batch)
                yield batch
    except ReadError:
        raise
    except Exception as exc:
        raise ReadError("HDF5_READ_FAILED", f"{asset.uri}: {exc}") from exc
