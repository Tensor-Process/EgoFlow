"""Validate pinned geometry and independent sensor layers against a shared source clock."""

from collections.abc import Sequence
from typing import Any

from egoflow.connectors.errors import optional_module
from egoflow.connectors.readers.hdf5 import local_dataset
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.annotations.layers import LAYERS, SENSORS, STATIC
from egoflow.datasets.contracts import Asset


def read_layers(hands: Asset | None, sensors: Asset | None, times: Sequence[int]) -> dict[str, Any]:
    np = optional_module("numpy", "video")
    fields: dict[str, Any] = {}
    for asset, auxiliary in ((hands, False), (sensors, True)):
        if asset is None:
            continue
        if auxiliary and asset == hands:
            continue
        if asset.media_type == "application/x-hdf5":
            h5py = optional_module("h5py", "trajectory")
            names = sorted(SENSORS if auxiliary else LAYERS.keys())
            with verified_open(asset, reuse=True) as handle, h5py.File(handle, "r") as data:
                if "timestamp_us" in data and not np.array_equal(
                    local_dataset(data, "timestamp_us")[:], times
                ):
                    raise ValueError("父样本原生轨迹与源视频帧不一致")
                # Confidence and camera poses come from the original recording,
                # even if this snapshot selected model predictions for geometry.
                fields["egodex_source_sha256"] = np.bytes_(data.attrs["source_sha256"])
                for name in names:
                    if name != "egodex_source_sha256" and name in data:
                        value = local_dataset(data, name)[()]
                        # HDF5 string encoding metadata cannot be stored by NumPy.
                        fields[name] = (
                            value.view(value.dtype.str) if value.dtype.kind == "S" else value
                        )
        else:
            with (
                verified_open(asset, reuse=True) as handle,
                np.load(handle, allow_pickle=False) as data,
            ):
                if not np.array_equal(data["timestamp_us"], times) or not np.array_equal(
                    data["frame_index"], np.arange(len(times))
                ):
                    raise ValueError("父样本手部标注与源视频帧不一致")
                for name in sorted(SENSORS) if auxiliary else data.files:
                    if name in data and name not in (
                        "timestamp_us",
                        "frame_index",
                        "end_us",
                        "source_frame_index",
                        "source_timestamp_us",
                    ):
                        fields[name] = data[name]
    for name, value in fields.items():
        if name not in STATIC and len(value) != len(times):
            raise ValueError(f"父样本 {name} 与源视频帧数不一致")
    return fields


def prediction_joints(data: Any, index: int | slice) -> tuple[Any, Any]:
    """Resolve one frame or a contiguous block of normalized EgoHand predictions."""
    np = optional_module("numpy", "video")
    xyz = (
        data["joints_wrist_relative"][index] + data["wrist_translation_camera"][index][..., None, :]
    )
    valid = data["geometry_valid"][index].copy()
    valid &= np.isfinite(xyz).all(axis=-1) & (xyz[..., 2] > 0)
    present = data["prediction_present"][index]
    valid &= present[..., None] if present.ndim == valid.ndim - 1 else present
    return xyz, valid
