"""Materialize native annotations without manufacturing an EgoHand or caption task."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sqlalchemy import text

from egoflow.connectors.errors import optional_module
from egoflow.connectors.readers.egodex import normalize_egodex
from egoflow.core.contracts import canonical_json
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.calibration_contracts import (
    CalibrationRegistration,
    CameraIntrinsics,
    CameraMatrix,
)
from egoflow.datasets.previews import draw_skeleton, encode_thumbnail, first_frame
from egoflow.persistence.annotation_assets import get_asset, publish_file, register_asset
from egoflow.persistence.calibration import insert_calibration
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.gallery import GalleryRepository

EVIDENCE = (
    "EgoDex /camera/intrinsic + MP4 dimensions. PINHOLE with zero distortion "
    "is an approximation for projection. Distortion was not measured."
)


def ensure_native(settings: LocalStorageConfig, repo: GalleryRepository, stream_id: str) -> None:
    """Attach once per RGB stream, including versions that reuse the same published recording."""
    with repo.engine.connect() as c:
        found = rows(
            c,
            """SELECT s.asset_id,s.locator_json,s.field_schema_json,s.sample_count,
            r.duration_us,cam.asset_id AS hdf5 FROM streams s
            JOIN recordings r ON r.id=s.recording_id
            JOIN streams cam ON cam.recording_id=s.recording_id AND cam.modality='camera_pose'
            WHERE s.id=:id AND s.modality='rgb'
            AND NOT EXISTS(SELECT 1 FROM egodex_annotations WHERE video_stream_id=s.id)""",
            id=stream_id,
        )
        if not found:
            return
        data = found[0]
        source = get_asset(c, data["hdf5"])
        video = get_asset(c, data["asset_id"])
    height, width, _ = next(
        field["sample_shape"]
        for field in json.loads(data["field_schema_json"])
        if field["name"] == "rgb"
    )
    with TemporaryDirectory() as tmp:
        output = Path(tmp) / "hands.hdf5"
        parsed = normalize_egodex(
            source,
            output,
            frames=data["sample_count"],
            width=width,
            height=height,
            duration_us=data["duration_us"],
        )
        summary = parsed.summary
        artifact = publish_file(settings, output, "application/x-hdf5")
        request = CalibrationRegistration(
            intrinsics=CameraIntrinsics(
                model="PINHOLE",
                image_width=width,
                image_height=height,
                camera_matrix=CameraMatrix(matrix_3x3=summary.intrinsic),
                distortion_coefficients=(),
            ),
            verification_state="estimated",
            source_kind="derived",
            evidence=EVIDENCE,
        )
        calibration_path = Path(tmp) / "intrinsics.json"
        calibration_path.write_text(
            canonical_json(request.intrinsics.model_dump(mode="json")), encoding="utf-8"
        )
        intrinsics = publish_file(settings, calibration_path, "application/json")
        thumb = None
        if parsed.first_valid.any():
            np = optional_module("numpy", "video")
            pixels, rotation, *_ = first_frame(
                video, json.loads(data["locator_json"])["track_index"]
            )
            draw = draw_skeleton(
                pixels, parsed.first_xyz, parsed.first_valid, np.asarray(summary.intrinsic)
            )
            if draw == "drawn":
                image = Path(tmp) / "hand.jpg"
                image.write_bytes(encode_thumbnail(pixels, rotation)[0])
                thumb = publish_file(settings, image, "image/jpeg")
    with repo.engine.begin() as c:
        # Reserve the writer before checking for a concurrent import or manual calibration.
        register_asset(c, artifact)
        if rows(c, "SELECT id FROM egodex_annotations WHERE video_stream_id=:id", id=stream_id):
            return
        if thumb:
            register_asset(c, thumb)
        cameras = rows(
            c,
            """SELECT id FROM camera_calibrations WHERE content_sha256=:sha
            AND evidence=:evidence AND verification_state='estimated' AND source_kind='derived'""",
            sha=intrinsics.sha256,
            evidence=EVIDENCE,
        )
        camera_id = cameras[0]["id"] if cameras else insert_calibration(c, request, intrinsics)
        c.execute(
            text("""INSERT INTO video_calibration_bindings
            (id,video_stream_id,calibration_id,evidence,created_at)
            SELECT :id,:stream,:camera,:evidence,:now WHERE NOT EXISTS
            (SELECT 1 FROM video_calibration_bindings WHERE video_stream_id=:stream)"""),
            dict(
                id=str(uuid4()),
                stream=stream_id,
                camera=camera_id,
                evidence=f"EgoDex {source.sha256} /camera/intrinsic, estimated PINHOLE",
                now=timestamp(),
            ),
        )
        c.execute(
            text("""INSERT INTO egodex_annotations(id,video_stream_id,hdf5_asset_id,
            artifact_id,calibration_id,thumbnail_asset_id,has_hand,draw_state,summary_json,created_at)
            VALUES(:id,:stream,:source,:artifact,:camera,:image,:has,:draw,:summary,:now)"""),
            dict(
                id=str(uuid4()),
                stream=stream_id,
                source=str(source.id),
                artifact=str(artifact.id),
                camera=camera_id,
                image=str(thumb.id) if thumb else None,
                has=int(summary.tracked_frames > 0),
                draw="drawn" if thumb else "no_drawable_hand",
                summary=summary.model_dump_json(),
                now=timestamp(),
            ),
        )
