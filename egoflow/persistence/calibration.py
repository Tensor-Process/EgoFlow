"""Immutable camera versions and explicit binding chains for published video streams."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import Connection, select

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.calibration_contracts import (
    CalibrationBindingRequest,
    CalibrationRegistration,
)
from egoflow.datasets.contracts import Asset
from egoflow.persistence import catalog_v1 as catalog
from egoflow.persistence import hand_pose_v1 as db
from egoflow.persistence.annotation_assets import register_asset
from egoflow.persistence.sqlite import metadata_engine, require_current_schema


class CalibrationRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)
        with self.engine.connect() as connection:
            require_current_schema(connection)

    def close(self) -> None:
        self.engine.dispose()

    def register(self, request: CalibrationRegistration, asset: Asset) -> dict[str, Any]:
        with self.engine.begin() as connection:
            identifier = insert_calibration(connection, request, asset)
        return self.get(identifier)

    def get(self, calibration_id: str) -> dict[str, Any]:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(db.calibrations).where(db.calibrations.c.id == calibration_id)
                )
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise ValueError("CALIBRATION_NOT_FOUND")
            return dict(row)

    def list_all(self) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    select(db.calibrations)
                    .order_by(db.calibrations.c.created_at.desc())
                    .limit(1000)
                ).mappings()
            ]

    def validate_video(self, stream_id: str, calibration_id: str) -> dict[str, Any]:
        camera = self.get(calibration_id)
        with self.engine.connect() as connection:
            stream = (
                connection.execute(
                    select(catalog.streams).where(
                        catalog.streams.c.id == stream_id, catalog.streams.c.modality == "rgb"
                    )
                )
                .mappings()
                .one_or_none()
            )
        if stream is None:
            raise ValueError("VIDEO_STREAM_NOT_FOUND")
        fields = stream["field_schema_json"]
        rgb = next((field for field in fields if field["name"] == "rgb"), None)
        if rgb is None or rgb["sample_shape"] != [camera["image_height"], camera["image_width"], 3]:
            raise ValueError("CALIBRATION_RESOLUTION_MISMATCH")
        return camera

    def bind(self, request: CalibrationBindingRequest) -> dict[str, Any]:
        self.validate_video(request.video_stream_id, request.calibration_id)
        row = {
            "id": str(uuid4()),
            **request.model_dump(),
            "created_at": datetime.now(UTC).isoformat(),
        }
        with self.engine.begin() as connection:
            connection.execute(db.bindings.insert().values(**row))
        return row

    def resolve(self, stream_id: str) -> str:
        with self.engine.connect() as connection:
            superseded = select(db.bindings.c.supersedes_id).where(
                db.bindings.c.supersedes_id.is_not(None)
            )
            identifier = connection.execute(
                select(db.bindings.c.calibration_id).where(
                    db.bindings.c.video_stream_id == stream_id,
                    db.bindings.c.id.not_in(superseded),
                )
            ).scalar_one_or_none()
        if identifier is None:
            raise ValueError(f"CALIBRATION_MISSING: {stream_id}")
        return str(identifier)


def insert_calibration(
    connection: Connection, request: CalibrationRegistration, asset: Asset
) -> str:
    identifier = str(uuid4())
    camera = request.intrinsics
    register_asset(connection, asset)
    connection.execute(
        db.calibrations.insert().values(
            id=identifier,
            schema_version="camera-intrinsics/1",
            camera_model=camera.model,
            image_width=camera.image_width,
            image_height=camera.image_height,
            parameters_json=camera.model_dump(mode="json"),
            content_sha256=camera.fingerprint,
            asset_id=str(asset.id),
            source_kind=request.source_kind,
            verification_state=request.verification_state,
            evidence=request.evidence,
            created_at=datetime.now(UTC).isoformat(),
        )
    )
    return identifier
