"""Shared video thumbnail rendering and binding for imports and caption clips."""

import json
import os
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import text

from egoflow.connectors.errors import optional_module
from egoflow.connectors.storage.local import (
    inspect_asset,
    verified_open,
)
from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.frame_layers import prediction_joints as prediction_joints
from egoflow.datasets.preview_contracts import GalleryError, ThumbnailRenderRequest
from egoflow.persistence.annotation_assets import get_asset, register_asset
from egoflow.persistence.gallery import GalleryRepository, rows, timestamp


class VideoPreviews:
    def __init__(self, settings: LocalStorageConfig):
        self.settings = settings
        self.repository = GalleryRepository(settings)

    def close(self) -> None:
        self.repository.close()

    def _stream(self, stream_id: str) -> dict[str, Any]:
        with self.repository.engine.connect() as c:
            found = rows(
                c,
                """SELECT s.*,a.sha256 AS video_sha256 FROM streams s JOIN assets a
                ON a.id=s.asset_id WHERE s.id=:id AND s.modality='rgb'""",
                id=stream_id,
            )
            if not found:
                raise GalleryError("VIDEO_NOT_FOUND", "视频流不存在")
            return found[0]

    def _reserve(self, request: ThumbnailRenderRequest) -> dict[str, Any]:
        stream = self._stream(str(request.video_stream_id))
        identity: dict[str, Any] = {
            "request": request.model_dump(mode="json"),
            "video_sha256": stream["video_sha256"],
            "locator": json.loads(stream["locator_json"]),
        }
        if request.hand_normalization_id:
            with self.repository.engine.connect() as c:
                extra = rows(
                    c,
                    """SELECT a.sha256,c.content_sha256 FROM hand_pose_normalizations n
                    JOIN assets a ON a.id=n.artifact_id JOIN camera_calibrations c ON c.id=:camera
                    WHERE n.id=:id""",
                    id=str(request.hand_normalization_id),
                    camera=str(request.calibration_id),
                )[0]
            identity["normalization_sha256"] = extra["sha256"]
            identity["calibration_sha256"] = extra["content_sha256"]
        key = content_digest(identity)
        filename = (
            f"{request.source_video_asset_id}_{request.video_stream_id}"
            + ("_hand" if request.kind == "hand" else "")
            + ".jpg"
        )
        params = {
            "id": str(uuid4()),
            "video": str(request.source_video_asset_id),
            "stream": str(request.video_stream_id),
            "kind": request.kind,
            "filename": filename,
            "base": str(request.base_thumbnail_id) if request.base_thumbnail_id else None,
            "normal": str(request.hand_normalization_id) if request.hand_normalization_id else None,
            "camera": str(request.calibration_id) if request.calibration_id else None,
            "key": key,
            "renderer": request.renderer_version,
            "now": timestamp(),
            "draw": "pending" if request.kind == "hand" else "not_applicable",
        }
        with self.repository.engine.begin() as c:
            c.execute(
                text("""INSERT INTO video_thumbnail_renders(id,source_video_asset_id,
                video_stream_id,kind,filename,base_thumbnail_id,hand_normalization_id,calibration_id,
                frame_index,image_transform_json,render_key,renderer_version,status,draw_state,
                created_at,updated_at) VALUES
                (:id,:video,:stream,:kind,:filename,:base,:normal,
                :camera,0,'{}',:key,:renderer,'pending',:draw,:now,:now)
                ON CONFLICT(render_key) DO NOTHING"""),
                params,
            )
            return rows(c, "SELECT * FROM video_thumbnail_renders WHERE render_key=:key", key=key)[
                0
            ]

    def ensure_original(self, stream_id: str) -> str:
        stream = self._stream(stream_id)
        request = ThumbnailRenderRequest(
            source_video_asset_id=UUID(stream["asset_id"]),
            video_stream_id=UUID(stream_id),
            kind="original",
        )
        row = self._reserve(request)
        if row["status"] != "ready":
            self.render(row["id"])
        with self.repository.engine.begin() as c:
            c.execute(
                text("""INSERT INTO video_preview_bindings(video_stream_id,
                base_thumbnail_id,updated_at) VALUES (:stream,:base,:now)
                ON CONFLICT(video_stream_id) DO UPDATE
                SET base_thumbnail_id=excluded.base_thumbnail_id,
                updated_at=excluded.updated_at"""),
                {"stream": stream_id, "base": row["id"], "now": timestamp()},
            )
        return str(row["id"])

    def activate_hand(self, normalization_id: str) -> str | None:
        np = optional_module("numpy", "video")
        with self.repository.engine.connect() as c:
            result = rows(
                c,
                """SELECT n.*,a.video_stream_id,a.calibration_id,a.video_sha256
                FROM hand_pose_normalizations n JOIN hand_pose_annotations a ON a.id=n.annotation_id
                WHERE n.id=:id AND a.status='succeeded'""",
                id=normalization_id,
            )
            if not result:
                return None
            normal = result[0]
            asset = get_asset(c, normal["artifact_id"])
        with verified_open(asset) as handle, np.load(handle, allow_pickle=False) as data:
            has_predictions = bool(np.asarray(data["prediction_present"]).any())
        self.ensure_original(normal["video_stream_id"])
        with self.repository.engine.begin() as c:
            # Writer first; an old cached result cannot replace a newer published normalization.
            c.execute(
                text("UPDATE video_preview_bindings SET updated_at=:now WHERE video_stream_id=:s"),
                {"now": timestamp(), "s": normal["video_stream_id"]},
            )
            current = rows(
                c,
                """SELECT n.id,n.created_at FROM video_preview_bindings p
                JOIN hand_pose_normalizations n ON n.id=p.active_hand_normalization_id
                WHERE p.video_stream_id=:s""",
                s=normal["video_stream_id"],
            )
            if (
                current
                and (current[0]["created_at"], current[0]["id"])
                >= (normal["created_at"], normal["id"])
                and current[0]["id"] != normalization_id
            ):
                return None
            c.execute(
                text("""UPDATE video_preview_bindings SET active_hand_normalization_id=:n,
                hand_has_predictions=:has,hand_thumbnail_id=CASE
                WHEN active_hand_normalization_id=:n
                THEN hand_thumbnail_id ELSE NULL END,
                generation=generation+CASE
                WHEN active_hand_normalization_id IS NOT :n THEN 1 ELSE 0 END,
                updated_at=:now WHERE video_stream_id=:s"""),
                {
                    "n": normalization_id,
                    "has": int(has_predictions),
                    "now": timestamp(),
                    "s": normal["video_stream_id"],
                },
            )
        return self.ensure_hand_preview(normalization_id)

    def ensure_hand_preview(self, normalization_id: str) -> str | None:
        """Reserve an immutable preview without changing the stream's active result."""
        with self.repository.engine.connect() as c:
            found = rows(
                c,
                """SELECT a.video_stream_id,a.calibration_id
                FROM hand_pose_normalizations n JOIN hand_pose_annotations a ON a.id=n.annotation_id
                WHERE n.id=:id AND a.status='succeeded'""",
                id=normalization_id,
            )
        if not found:
            return None
        normal = found[0]
        base = self.ensure_original(normal["video_stream_id"])
        stream = self._stream(normal["video_stream_id"])
        preview = self._reserve(
            ThumbnailRenderRequest(
                source_video_asset_id=UUID(stream["asset_id"]),
                video_stream_id=UUID(normal["video_stream_id"]),
                kind="hand",
                base_thumbnail_id=UUID(base),
                hand_normalization_id=UUID(normalization_id),
                calibration_id=UUID(normal["calibration_id"]),
            )
        )
        return str(preview["id"])

    def render(self, render_id: str) -> None:
        with self.repository.engine.begin() as c:
            row = rows(c, "SELECT * FROM video_thumbnail_renders WHERE id=:id", id=render_id)[0]
            if row["status"] == "ready":
                return
            c.execute(
                text(
                    "UPDATE video_thumbnail_renders SET status='running',error_code=NULL "
                    "WHERE id=:id"
                ),
                {"id": render_id},
            )
            video = get_asset(c, row["source_video_asset_id"])
        try:
            stream = self._stream(row["video_stream_id"])
            locator = json.loads(stream["locator_json"])
            pixels, rotation, transform, pts, time_base = first_frame(video, locator["track_index"])
            draw = "not_applicable"
            if row["kind"] == "hand":
                draw = self._draw_hand(pixels, row)
            body, width, height = encode_thumbnail(pixels, rotation)
            directory = self.settings.assets_directory / "thumbnails" / row["render_key"]
            directory.mkdir(parents=True, exist_ok=True)
            target = directory / row["filename"]
            with NamedTemporaryFile(dir=directory, delete=False) as temporary:
                path = Path(temporary.name)
                try:
                    temporary.write(body)
                    temporary.flush()
                    os.fsync(temporary.fileno())
                    try:
                        os.link(path, target)
                    except FileExistsError:
                        if target.read_bytes() != body:
                            raise GalleryError(
                                "THUMBNAIL_CHANGED", "已存在的缩略图内容发生变化"
                            ) from None
                finally:
                    path.unlink(missing_ok=True)
            descriptor = os.open(directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            asset = inspect_asset(target, "image/jpeg", datetime.now(UTC)).model_copy(
                update={"managed": True}
            )
            transform.update({"width": width, "height": height, "fit": "contain"})
            with self.repository.engine.begin() as c:
                register_asset(c, asset)
                c.execute(
                    text("""UPDATE video_thumbnail_renders SET status='ready',
                    thumbnail_asset_id=:asset,frame_pts=:pts,time_base_num=:num,time_base_den=:den,
                    width=:w,height=:h,image_transform_json=:transform,draw_state=:draw,updated_at=:now
                    WHERE id=:id AND status<>'ready'"""),
                    {
                        "id": render_id,
                        "asset": str(asset.id),
                        "pts": pts,
                        "num": time_base.numerator if time_base else None,
                        "den": time_base.denominator if time_base else None,
                        "w": width,
                        "h": height,
                        "transform": json.dumps(transform),
                        "draw": draw,
                        "now": timestamp(),
                    },
                )
                if row["kind"] == "hand":
                    c.execute(
                        text("""UPDATE video_preview_bindings SET hand_thumbnail_id=:id,
                        updated_at=:now WHERE video_stream_id=:stream
                        AND active_hand_normalization_id=:normal AND base_thumbnail_id=:base"""),
                        {
                            "id": render_id,
                            "stream": row["video_stream_id"],
                            "now": timestamp(),
                            "normal": row["hand_normalization_id"],
                            "base": row["base_thumbnail_id"],
                        },
                    )
        except Exception as exc:
            with self.repository.engine.begin() as c:
                c.execute(
                    text("""UPDATE video_thumbnail_renders SET status='failed',
                    error_code=:code,draw_state=CASE WHEN kind='hand' THEN 'failed'
                    ELSE 'not_applicable' END,updated_at=:now WHERE id=:id AND status<>'ready'"""),
                    {
                        "id": render_id,
                        "code": getattr(exc, "code", "THUMBNAIL_RENDER_FAILED"),
                        "now": timestamp(),
                    },
                )
            raise

    def _draw_hand(self, pixels: Any, row: dict[str, Any]) -> str:
        np = optional_module("numpy", "video")
        with self.repository.engine.connect() as c:
            normal = rows(
                c,
                "SELECT * FROM hand_pose_normalizations WHERE id=:id",
                id=row["hand_normalization_id"],
            )[0]
            camera = rows(
                c, "SELECT * FROM camera_calibrations WHERE id=:id", id=row["calibration_id"]
            )[0]
            asset = get_asset(c, normal["artifact_id"])
        camera_json = json.loads(camera["parameters_json"])
        if (camera["image_width"], camera["image_height"]) != (pixels.shape[1], pixels.shape[0]):
            raise GalleryError("CALIBRATION_RESOLUTION_MISMATCH", "标定分辨率与首帧不一致")
        if camera["camera_model"] not in {"PINHOLE", "KB4"}:
            raise GalleryError("UNSUPPORTED_PREVIEW_CAMERA", "该相机模型尚不支持本地预览投影")
        k = np.asarray(camera_json["camera_matrix"]["matrix_3x3"])
        with verified_open(asset) as handle, np.load(handle, allow_pickle=False) as data:
            matches = np.flatnonzero(data["frame_index"] == 0)
            if len(matches) != 1:
                return "no_drawable_hand"
            index = int(matches[0])
            xyz, valid = prediction_joints(data, index)
        distortion = (
            camera_json["distortion_coefficients"] if camera["camera_model"] == "KB4" else None
        )
        return draw_skeleton(pixels, xyz, valid, k, distortion)


def first_frame(video: Any, track_index: int) -> tuple[Any, int, dict[str, Any], Any, Any]:
    av = optional_module("av", "video")
    with verified_open(video) as handle, av.open(handle, mode="r") as container:
        track = next(t for t in container.streams.video if t.index == track_index)
        frame = next(container.decode(track))
        if frame.is_corrupt:
            raise GalleryError("FIRST_FRAME_CORRUPT", "首帧无法解码")
        pixels = frame.to_ndarray(format="rgb24")
        rotation = int(frame.rotation)
        if rotation % 90:
            raise GalleryError("UNSUPPORTED_ROTATION", "暂不支持非直角旋转的视频")
        transform = {
            "source_width": frame.width,
            "source_height": frame.height,
            "rotation_ccw": rotation,
            "frame_index": 0,
        }
        pts, time_base = frame.pts, frame.time_base
    return pixels, rotation, transform, pts, time_base


def encode_thumbnail(pixels: Any, rotation: int) -> tuple[bytes, int, int]:
    av = optional_module("av", "video")
    np = optional_module("numpy", "video")
    pixels = np.ascontiguousarray(np.rot90(pixels, rotation // 90))
    scale = min(1.0, 640 / pixels.shape[1], 360 / pixels.shape[0])
    width = max(2, int(pixels.shape[1] * scale) // 2 * 2)
    height = max(2, int(pixels.shape[0] * scale) // 2 * 2)
    thumbnail = av.VideoFrame.from_ndarray(pixels, format="rgb24").reformat(
        width=width, height=height, format="yuvj420p"
    )
    codec = av.CodecContext.create("mjpeg", "w")
    codec.width, codec.height, codec.pix_fmt = width, height, "yuvj420p"
    codec.time_base = Fraction(1, 1)
    body = b"".join(bytes(p) for p in codec.encode(thumbnail))
    body += b"".join(bytes(p) for p in codec.encode(None))
    if not body:
        raise GalleryError("JPEG_ENCODING_FAILED", "无法生成缩略图")
    return body, width, height


def project_joints(
    xyz: Any, valid: Any, k: Any, width: int, height: int, distortion: Any = None
) -> tuple[Any, Any]:
    """Project camera coordinates before display rotation. Leading axes are preserved."""
    np = optional_module("numpy", "video")
    valid = valid.copy()
    xyz = np.where(valid[..., None], xyz, 0)
    z = np.where(valid, xyz[..., 2], 1)
    xy = xyz[..., :2] / z[..., None]
    if distortion is not None:
        radius = np.linalg.norm(xy, axis=-1)
        theta = np.arctan(radius)
        theta2 = theta * theta
        d = distortion
        theta_d = theta * (
            1 + d[0] * theta2 + d[1] * theta2**2 + d[2] * theta2**3 + d[3] * theta2**4
        )
        xy *= np.divide(theta_d, radius, out=np.ones_like(radius), where=radius > 0)[..., None]
    uv = xy * np.array([k[0, 0], k[1, 1]]) + np.array([k[0, 2], k[1, 2]])
    valid &= (uv[..., 0] >= 0) & (uv[..., 0] < width) & (uv[..., 1] >= 0) & (uv[..., 1] < height)
    return uv, valid


def hand_edges() -> list[tuple[int, int]]:
    """SOMA-25, with the wrist at index 0 and four thumb joints."""
    edges = [(0, 1), (1, 2), (2, 3), (3, 4)]
    for start in (5, 10, 15, 20):
        edges += [(0, start), *((i, i + 1) for i in range(start, start + 4))]
    return edges


def draw_skeleton(pixels: Any, xyz: Any, valid: Any, k: Any, distortion: Any = None) -> str:
    """Project matching left/right 25-joint arrays before display rotation and resizing."""
    np = optional_module("numpy", "video")
    height, width = pixels.shape[:2]
    uv, valid = project_joints(xyz, valid, k, width, height, distortion)
    edges = hand_edges()
    radius = max(2, width // 500)
    for hand, color in enumerate(((70, 225, 110), (90, 135, 255))):
        for a, b in edges:
            if valid[hand, a] and valid[hand, b]:
                pa, pb = uv[hand, a], uv[hand, b]
                length = int(np.linalg.norm(pb - pa)) + 1
                line = np.rint(np.linspace(pa, pb, length)).astype(int)
                for dx in range(-radius // 2, radius // 2 + 1):
                    for dy in range(-radius // 2, radius // 2 + 1):
                        x = np.clip(line[:, 0] + dx, 0, width - 1)
                        y = np.clip(line[:, 1] + dy, 0, height - 1)
                        pixels[y, x] = color
        for point, ok in zip(uv[hand], valid[hand], strict=True):
            if ok:
                x, y = np.rint(point).astype(int)
                pixels[
                    max(0, y - radius) : min(height, y + radius + 1),
                    max(0, x - radius) : min(width, x + radius + 1),
                ] = (245, 245, 245)
    return "drawn" if bool(valid.any()) else "no_drawable_hand"
