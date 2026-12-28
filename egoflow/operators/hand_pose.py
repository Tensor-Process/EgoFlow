"""SOMA-25 normalization and explicit heuristic masks. No SQL, catalog or HTTP calls."""

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Literal

from pydantic import Field

from egoflow.core.contracts import Contract, NonEmpty, content_digest
from egoflow.operators.soma import camera_rotations

LEGACY_PARSER_VERSION = "egohand-soma25/1"
PARSER_VERSION = "egohand-soma25/2"


class HandPoseError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class HandModelIdentity(Contract):
    backend: Literal["local_grpc"] = "local_grpc"
    model_id: Literal["egohand"] = "egohand"
    model_revision: NonEmpty
    profile: dict[str, Any]


class HandPoseConfig(Contract):
    deployment_revision: NonEmpty
    wait_timeout_seconds: float = Field(default=7200, gt=0, le=86400)
    local_model_identity: HandModelIdentity

    @property
    def inference_identity(self) -> dict[str, Any]:
        return self.local_model_identity.model_dump(mode="json")


@dataclass(frozen=True)
class NormalizedHandPose:
    arrays: dict[str, Any]
    metadata: dict[str, Any]


def normalize_zip(
    path: Path | BinaryIO,
    *,
    job_id: str,
    intrinsics_sha256: str,
    timestamp_us: list[int],
    end_us: int,
) -> NormalizedHandPose:
    """Join each hand by source frame ID; never zip sparse left/right rows together."""
    import hashlib

    import numpy as np

    times = np.asarray(timestamp_us, dtype=np.int64)
    count = len(times)
    if (
        not 0 < count <= 100_000
        or np.any(np.diff(times) <= 0)
        or times[0] < 0
        or end_us <= times[-1]
    ):
        raise HandPoseError(
            "INVALID_TIMELINE", "strict source timestamps and end boundary required"
        )
    joints = np.zeros((count, 2, 25, 3), dtype=np.float32)
    wrist = np.zeros((count, 2, 3), dtype=np.float32)
    present = np.zeros((count, 2), dtype=np.bool_)
    finite = np.zeros((count, 2, 25), dtype=np.bool_)
    transforms: dict[str, Any] = {}
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or len(names) > 10_000:
                raise ValueError("duplicate or excessive ZIP entries")
            for info in archive.infolist():
                member_path = PurePosixPath(info.filename)
                if member_path.is_absolute() or ".." in member_path.parts or "\\" in info.filename:
                    raise ValueError("unsafe ZIP path")

            def read_one(suffix: str, limit: int) -> bytes:
                matches = [name for name in names if name == suffix or name.endswith("/" + suffix)]
                if len(matches) != 1 or archive.getinfo(matches[0]).file_size > limit:
                    raise ValueError("missing, ambiguous or excessive result member")
                return archive.read(matches[0])

            calibration = read_one("intrinsics.json", 1024 * 1024)
            if hashlib.sha256(calibration).hexdigest() != intrinsics_sha256:
                raise HandPoseError(
                    "INTRINSICS_MISMATCH", "result intrinsics differ from input file"
                )
            manifest = json.loads(read_one("manifest.json", 1024 * 1024))
            if manifest.get("job_id") != job_id or manifest.get("model") != "egohand":
                raise ValueError("result manifest identity mismatch")
            for hand, name in enumerate(("left_results.npz", "right_results.npz")):
                payload = read_one(name, 512 * 1024 * 1024)
                with zipfile.ZipFile(io.BytesIO(payload)) as inner:
                    if sum(info.file_size for info in inner.infolist()) > 1024 * 1024 * 1024:
                        raise ValueError("NPZ exceeds expanded size limit")
                with np.load(io.BytesIO(payload), allow_pickle=False) as data:
                    n_value = data["num_frames"]
                    if n_value.shape != () or n_value.dtype.kind not in "iu":
                        raise ValueError("invalid prediction count")
                    n = int(n_value)
                    frames = data["frame_names"]
                    if frames.shape != (n,) or not 0 <= n <= count:
                        raise ValueError("invalid source frame mapping")
                    if n == 0:
                        continue
                    if frames.dtype.kind not in "US":
                        raise ValueError("expected string source frame IDs")
                    indices = np.asarray([int(value) for value in frames], dtype=np.int64)
                    if (
                        len(set(indices.tolist())) != n
                        or np.any(indices < 0)
                        or np.any(indices >= count)
                    ):
                        raise ValueError("duplicate or out-of-range source frames")
                    xyz, translation = data["joints"], data["cam_t"]
                    if (
                        xyz.shape != (n, 25, 3)
                        or translation.shape != (n, 3)
                        or xyz.dtype.kind not in "fiu"
                        or translation.dtype.kind not in "fiu"
                    ):
                        raise ValueError("unsupported SOMA-25 arrays")
                    with np.errstate(over="ignore", invalid="ignore"):
                        xyz = xyz.astype(np.float32)
                        translation = translation.astype(np.float32)
                        valid = (
                            np.isfinite(xyz).all(axis=-1)
                            & np.isfinite(translation).all(axis=-1)[:, None]
                        )
                        # Positive camera depth is a validity check, not visibility/confidence.
                        valid &= (xyz[..., 2] + translation[:, None, 2]) > 0
                    present[indices, hand] = True
                    finite[indices, hand] = valid
                    joints[indices, hand] = np.where(np.isfinite(xyz), xyz, 0)
                    wrist[indices, hand] = np.where(np.isfinite(translation), translation, 0)
                    if "hand_poses" in data:
                        poses = data["hand_poses"]
                        if poses.shape[:1] != (n,):
                            raise ValueError("SOMA frame count mismatch")
                        if not transforms:
                            transforms["camera_from_joint"] = np.zeros(
                                (*finite.shape, 4, 4), dtype=np.float32
                            )
                            transforms["rotation_valid"] = np.zeros_like(finite)
                        rotation, ok = camera_rotations(hand, poses)
                        target = transforms["camera_from_joint"]
                        target[indices, hand, :, :3, :3] = rotation
                        target[indices, hand, :, :3, 3] = (
                            joints[indices, hand] + wrist[indices, hand, None]
                        )
                        target[indices, hand, :, 3, 3] = 1
                        transforms["rotation_valid"][indices, hand] = ok & valid
    except HandPoseError:
        raise
    except (ValueError, KeyError, TypeError, OverflowError, zipfile.BadZipFile, OSError):
        raise HandPoseError(
            "INVALID_HAND_RESULT", f"ZIP/NPZ does not match {PARSER_VERSION}"
        ) from None
    return NormalizedHandPose(
        arrays={
            **transforms,
            "frame_index": np.arange(count, dtype=np.int64),
            "timestamp_us": times,
            "end_us": np.asarray(end_us, dtype=np.int64),
            "joints_wrist_relative": joints,
            "wrist_translation_camera": wrist,
            "prediction_present": present,
            "geometry_valid": finite,
            "imputed": np.zeros_like(finite),
        },
        metadata={
            "parser_version": PARSER_VERSION,
            "skeleton": "SOMA-25",
            "hand_order": ["left", "right"],
            "unit": "meter",
            "coordinates": "camera_x_right_y_down_z_forward",
            "joint_order": "wrist:0,thumb:1-4,index:5-9,middle:10-14,ring:15-19,little:20-24",
            "frame_count": count,
            "server_manifest": manifest,
            "note": "geometry_valid is not visibility, calibrated confidence or ground truth",
        },
    )


class MotionEligibilityPolicy(Contract):
    version: Literal["motion-eligibility/1"] = "motion-eligibility/1"
    hands: Literal["left", "right", "either", "both"] = "both"
    require_verified_calibration: bool = True
    min_window_us: int = Field(default=500_000, strict=True, ge=1)
    max_frame_gap_us: int = Field(default=100_000, strict=True, ge=1)
    max_joint_speed_mps: float = Field(default=5, gt=0)
    max_hand_radius_m: float = Field(default=0.5, gt=0)

    @property
    def fingerprint(self) -> str:
        return content_digest(self.model_dump(mode="json"))


def evaluate_motion(
    arrays: dict[str, Any],
    policy: MotionEligibilityPolicy,
    *,
    verified_calibration: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Conservative configurable heuristics; do not bridge gaps or impute trajectories."""
    import numpy as np

    times = arrays["timestamp_us"]
    geometry = arrays["geometry_valid"].copy()
    xyz = arrays["joints_wrist_relative"] + arrays["wrist_translation_camera"][:, :, None, :]
    radius = np.linalg.norm(arrays["joints_wrist_relative"], axis=-1)
    valid = geometry & (radius <= policy.max_hand_radius_m)
    dt = np.diff(times)
    adjacent = (dt > 0) & (dt <= policy.max_frame_gap_us)
    with np.errstate(over="ignore", invalid="ignore"):
        speed = np.linalg.norm(np.diff(xyz, axis=0), axis=-1) / (dt[:, None, None] / 1e6)
    jumps = (speed > policy.max_joint_speed_mps) & valid[1:] & valid[:-1] & adjacent[:, None, None]
    valid[1:] &= ~jumps
    valid[:-1] &= ~jumps
    reasons: list[str] = []
    if policy.require_verified_calibration and not verified_calibration:
        valid[:] = False
        reasons.append("CALIBRATION_NOT_VERIFIED")
    hand_valid = valid.all(axis=-1)
    fraction = hand_valid.mean(axis=0)
    if policy.hands == "both":
        eligible = hand_valid.all(axis=1)
    elif policy.hands == "either":
        eligible = hand_valid.any(axis=1)
    else:
        eligible = hand_valid[:, 0 if policy.hands == "left" else 1]
    windows: list[dict[str, int]] = []
    # Split 'either' windows on changes of the available hand as well as gaps.
    segments = np.full(hand_valid.shape, -1, dtype=np.int64)
    for hand in range(2):
        segment = -1
        for i in range(len(times)):
            if hand_valid[i, hand]:
                if i == 0 or not hand_valid[i - 1, hand] or not adjacent[i - 1]:
                    segment += 1
                segments[i, hand] = segment
    start: int | None = None
    for i in range(len(times) + 1):
        boundary = (
            i == len(times)
            or not eligible[i]
            or (
                i > 0
                and (
                    not adjacent[i - 1]
                    or (
                        policy.hands == "either"
                        and not np.array_equal(hand_valid[i], hand_valid[i - 1])
                    )
                )
            )
        )
        if boundary and start is not None:
            # Never extend a sample over a large temporal gap.
            end = int(times[i]) if i < len(times) and adjacent[i - 1] else int(times[i - 1])
            if i == len(times):
                end = min(int(arrays["end_us"]), int(times[-1]) + policy.max_frame_gap_us)
            if end - int(times[start]) >= policy.min_window_us:
                windows.append(
                    {
                        "start_us": int(times[start]),
                        "end_us": end,
                        "start_frame": start,
                        "end_frame_exclusive": i,
                    }
                )
            start = None
        if i < len(times) and eligible[i] and start is None:
            start = i
    usable = (
        bool(windows)
        and len(windows) == 1
        and windows[0]["start_frame"] == 0
        and windows[0]["end_frame_exclusive"] == len(times)
        and windows[0]["end_us"] == int(arrays["end_us"])
    )
    if not windows:
        reasons.append("NO_VALID_WINDOW")
    summary = {
        "usability": "usable" if usable else "partial" if windows else "unusable",
        "left_valid_fraction": float(fraction[0]),
        "right_valid_fraction": float(fraction[1]),
        "windows_json": windows,
        "reasons_json": reasons,
    }
    derived = {
        **arrays,
        "supervision_valid": valid,
        "track_segment_id": segments,
        "transition_valid": valid[1:] & valid[:-1] & adjacent[:, None, None],
    }
    return summary, derived
