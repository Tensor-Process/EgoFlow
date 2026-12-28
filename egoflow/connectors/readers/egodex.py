"""Frame-aligned EgoDex hands in camera coordinates. The original HDF5 stays immutable."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from egoflow.connectors.errors import ReadError, optional_module
from egoflow.connectors.readers.hdf5 import local_dataset, probe_hdf5
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.contracts import Asset
from egoflow.datasets.preview_contracts import EgoDexSummary

# This order matches the workbench's 25-joint edges. Missing joints keep their slot.
_FINGER_JOINTS = ("Metacarpal", "Knuckle", "IntermediateBase", "IntermediateTip", "Tip")
HAND_NAMES = tuple(
    side + joint
    for side in ("left", "right")
    for joint in (
        "Hand",
        *("Thumb" + part for part in _FINGER_JOINTS[1:]),
        *(
            finger + "Finger" + part
            for finger in ("Index", "Middle", "Ring", "Little")
            for part in _FINGER_JOINTS
        ),
    )
)


def _string(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _strings(value: Any) -> tuple[str, ...]:
    return tuple(
        s for item in (value if isinstance(value, list) else [value]) if (s := _string(item))
    )


def description_key(attrs: Any) -> str | None:
    """Do not silently use the opposite instruction for a reversible task."""
    direction = str(attrs.get("which_llm_description", "")).strip()
    reversible = attrs.get("llm_type", attrs.get("type")) == "reversible"
    if not direction and (
        reversible or _string(attrs.get("llm_description2")) or _string(attrs.get("description2"))
    ):
        return None
    if direction not in ("", "1", "2"):
        return None
    suffix = "2" if direction == "2" else ""
    return next(
        (
            key
            for key in ("llm_description" + suffix, "description" + suffix)
            if _string(attrs.get(key))
        ),
        None,
    )


@dataclass(frozen=True)
class NativeHands:
    summary: EgoDexSummary
    first_xyz: Any
    first_valid: Any


def geometry_mask(src: Any, frames: int) -> Any:
    """Read optional EgoFlow QC, keeping it separate from detector confidence."""
    if src.get("egoflow", getlink=True) is None:
        return None
    mask = local_dataset(src, "egoflow/geometry_valid")
    if mask.shape != (frames, 2, 25) or mask.dtype.kind != "b":
        raise ReadError("EGODEX_SHAPE_MISMATCH", "EgoFlow 双手质检掩码无效")
    return mask


def normalize_egodex(
    asset: Asset, output: Path, *, frames: int, width: int, height: int, duration_us: int | None
) -> NativeHands:
    """Read bounded slabs, retaining transforms, unmodified confidences and validity separately."""
    np = optional_module("numpy", "video")
    h5py = optional_module("h5py", "trajectory")
    info = probe_hdf5(asset, video_frames=frames)
    attrs = info.attributes
    assert isinstance(attrs, dict)
    key = description_key(attrs)
    k = np.asarray(info.intrinsic, dtype=np.float64)
    tracked = confidence_samples = 0
    confidence_sum = 0.0
    first_xyz = first_valid = None
    with (
        verified_open(asset) as handle,
        h5py.File(handle, "r") as src,
        h5py.File(output, "w") as out,
    ):
        camera = local_dataset(src, "transforms/camera")
        quality = geometry_mask(src, frames)
        hands = {
            i: local_dataset(src, f"transforms/{name}")
            for i, name in enumerate(HAND_NAMES)
            if name in info.transform_names
        }
        scores = {name: local_dataset(src, f"confidences/{name}") for name in info.confidence_names}
        score_columns = {name: i for i, name in enumerate(info.confidence_names)}
        out.attrs["schema"] = "egodex-native/1"
        out.attrs["source_sha256"] = asset.sha256
        out.attrs["root_attributes_json"] = json.dumps(attrs, ensure_ascii=False)
        out["intrinsic"] = k
        out["hand_names"] = np.asarray(HAND_NAMES, dtype="S").reshape(2, 25)
        out["confidence_names"] = np.asarray([name.encode() for name in scores], dtype="S")

        def series(name: str, shape: tuple[int, ...], dtype: str) -> Any:
            return out.create_dataset(
                name,
                (frames, *shape),
                dtype=dtype,
                chunks=(min(128, frames), *shape),
                compression="lzf",
                shuffle=True,
                track_times=False,
            )

        cameras = series("world_from_camera", (4, 4), "f8")
        poses = series("camera_from_joint", (2, 25, 4, 4), "f8")
        mask = series("valid", (2, 25), "bool")
        confidence = series("confidences", (len(scores),), "f8") if scores else None
        for start in range(0, frames, 128):
            end = min(start + 128, frames)
            block = slice(start, end)
            cam = np.asarray(camera[block], dtype=np.float64)
            cameras[block] = cam
            finite = np.isfinite(cam).all(axis=(1, 2))
            invertible = finite & (
                np.abs(np.linalg.det(np.where(finite[:, None, None], cam, 0))) > 1e-10
            )
            inverse = np.full_like(cam, np.nan)
            inverse[invertible] = np.linalg.inv(cam[invertible])
            world = np.full((end - start, 50, 4, 4), np.nan)
            for i, dataset in hands.items():
                world[:, i] = dataset[block]
            with np.errstate(invalid="ignore", over="ignore"):
                relative = (inverse[:, None] @ world).reshape(-1, 2, 25, 4, 4)
            poses[block] = relative
            valid = np.isfinite(relative).all(axis=(-2, -1)) & (relative[..., 2, 3] > 0)
            if quality is not None:
                valid &= quality[block]
            if confidence is not None:
                values = np.stack([d[block] for d in scores.values()], axis=1).astype(np.float64)
                confidence[block] = values
                for i in hands:
                    column = score_columns.get(HAND_NAMES[i])
                    if column is not None:
                        score = values[:, column]
                        valid[:, i // 25, i % 25] &= score > 0
                        confidence_sum += float(score.sum())
                        confidence_samples += len(score)
            mask[block] = valid
            # A wrist alone does not constitute a hand skeleton.
            tracked += int(valid[:, :, 1:].any(axis=(1, 2)).sum())
            if start == 0:
                first_xyz = relative[0, :, :, :3, 3].copy()
                first_valid = valid[0].copy()
                first_valid &= first_valid[:, 1:].any(axis=1)[:, None]
    summary = EgoDexSummary(
        task=_string(attrs.get("task")),
        description=_string(attrs[key]) if key else None,
        description_key=key,
        objects=_strings(attrs.get("llm_objects")) or _strings(attrs.get("object")),
        verbs=_strings(attrs.get("llm_verbs")),
        environment=_string(attrs.get("environment")),
        frame_count=frames,
        duration_us=duration_us,
        hand_joint_count=len(hands),
        confidence_count=len(scores),
        tracked_frames=tracked,
        mean_hand_confidence=confidence_sum / confidence_samples if confidence_samples else None,
        image_width=width,
        image_height=height,
        intrinsic=k.tolist(),
    )
    return NativeHands(summary, first_xyz, first_valid)
