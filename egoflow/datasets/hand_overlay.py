"""Time-indexed 2D hand overlays for playback, using the thumbnail projection rules."""

from typing import Any

from egoflow.connectors.errors import optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.contracts import Asset
from egoflow.datasets.frame_clock import frame_clock
from egoflow.datasets.preview_contracts import GalleryError, HandOverlay, HandTrack
from egoflow.datasets.previews import hand_edges, prediction_joints, project_joints

# Bound both projection work and the size of a browser response for long recordings.
WINDOW_FRAMES = 2048


def presentation_times(
    asset: Asset, frame_count: int | None, track_index: int | None = None
) -> list[int]:
    """Use video sample PTS in presentation order, including B-frame reordering."""
    return list(frame_clock(asset, frame_count, track_index))


def _window(times: Any, frame_count: int, start_us: int) -> slice:
    np = optional_module("numpy", "video")
    if len(times) != frame_count or not len(times) or np.any(np.diff(times) <= 0):
        raise GalleryError("INVALID_TIMELINE", "手部标注缺少有效的逐帧时间戳")
    index = max(0, int(np.searchsorted(times, start_us, side="right")) - 1)
    start = index // WINDOW_FRAMES * WINDOW_FRAMES
    return slice(start, min(start + WINDOW_FRAMES, frame_count))


def _track_window(track: HandTrack, times: Any, start_us: int) -> tuple[Any, slice, slice]:
    if track.stop_frame is None:
        block = _window(times, track.frame_count, start_us)
        return times, block, block
    first, stop = track.first_frame, track.stop_frame
    if (
        len(times) != track.frame_count
        or not 0 <= first < stop <= len(times)
        or times[first] != track.first_pts_us
    ):
        raise GalleryError("INVALID_TIMELINE", "动作区间与手部标注未对齐")
    local = times[first:stop] - track.first_pts_us
    block = _window(local, stop - first, start_us)
    return local, block, slice(first + block.start, first + block.stop)


def _read_joints(track: HandTrack, start_us: int) -> tuple[Any, slice, Any, Any]:
    np = optional_module("numpy", "video")
    if track.source == "egodex":
        h5py = optional_module("h5py", "trajectory")
        times = np.asarray(presentation_times(track.video, track.frame_count))
        times, block, source_block = _track_window(track, times, start_us)
        with verified_open(track.artifact) as handle, h5py.File(handle, "r") as data:
            xyz = data["camera_from_joint"][source_block, :, :, :3, 3]
            valid = data["valid"][source_block]
            # As in normalize_egodex, an isolated wrist is not a tracked hand.
            valid &= valid[..., 1:].any(axis=-1, keepdims=True)
    else:
        with verified_open(track.artifact) as handle, np.load(handle, allow_pickle=False) as data:
            times = data["timestamp_us"]
            times, block, source_block = _track_window(track, times, start_us)
            xyz, valid = prediction_joints(data, source_block)
    return times, block, xyz, valid


def hand_overlay(track: HandTrack, start_us: int) -> HandOverlay:
    np = optional_module("numpy", "video")
    camera = track.camera
    if camera.model not in {"PINHOLE", "KB4"}:
        raise GalleryError("UNSUPPORTED_PREVIEW_CAMERA", "该相机模型尚不支持本地预览投影")
    width, height = camera.image_width, camera.image_height
    times, block, xyz, valid = _read_joints(track, start_us)
    uv, visible = project_joints(
        xyz,
        valid,
        np.asarray(camera.camera_matrix.matrix_3x3),
        width,
        height,
        camera.distortion_coefficients or None,
    )
    # Match np.rot90 in encode_thumbnail and the browser's display orientation.
    xy = np.rint(np.clip(uv, 0, [width - 1, height - 1]))
    for _ in range((track.rotation_ccw % 360) // 90):
        xy = np.stack((xy[..., 1], width - 1 - xy[..., 0]), axis=-1)
        width, height = height, width
    points = np.where(visible[..., None], xy, -1).astype(np.int32)
    return HandOverlay(
        source=track.source,
        width=width,
        height=height,
        edges=hand_edges(),
        timestamp_us=times[block].tolist(),
        points=points.reshape(len(points), -1).tolist(),
        next_us=int(times[block.stop]) if block.stop < len(times) else None,
    )
