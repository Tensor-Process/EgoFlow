"""Short transactions for hand inference, immutable normalized versions and QC evaluations."""

import json
from typing import Any
from uuid import uuid4

from sqlalchemy import Column, MetaData, String, Table, select
from sqlalchemy.exc import IntegrityError

from egoflow.connectors.storage.local import verified_open
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.contracts import Asset
from egoflow.datasets.hand_annotation_task_contracts import HandPoseInputRef
from egoflow.operators.hand_pose import HandPoseError
from egoflow.persistence import hand_pose_v1 as db
from egoflow.persistence.annotation_assets import get_asset, register_asset
from egoflow.persistence.common import timestamp as timestamp
from egoflow.persistence.sqlite import metadata_engine, require_current_schema

annotations = Table(
    "hand_pose_annotations",
    MetaData(),
    *(
        Column(c.name, c.type, primary_key=c.primary_key)
        for c in db.annotations.columns
        if c.name != "endpoint"
    ),
    Column("dataset_item_id", String),
    Column("backend", String),
    Column("inference_request_id", String),
)


class HandPoseRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)
        with self.engine.connect() as connection:
            require_current_schema(connection)

    def close(self) -> None:
        self.engine.dispose()

    def get(self, annotation_id: str) -> dict[str, Any]:
        with self.engine.connect() as connection:
            row = (
                connection.execute(select(annotations).where(annotations.c.id == annotation_id))
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise HandPoseError("HAND_ANNOTATION_NOT_FOUND", "hand annotation does not exist")
            return dict(row)

    def find_stream(self, stream_id: str, fingerprint: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(annotations)
                    .where(
                        annotations.c.video_stream_id == stream_id,
                        annotations.c.backend == "local_grpc",
                        annotations.c.request_sha256 == fingerprint,
                        annotations.c.status != "failed",
                    )
                    .order_by(annotations.c.created_at.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def asset(self, asset_id: str) -> Asset:
        with self.engine.connect() as connection:
            return get_asset(connection, asset_id)

    def timeline(self, ref: HandPoseInputRef) -> tuple[list[int], list[bool], int]:
        with verified_open(self.asset(str(ref.timeline_asset_id))) as handle:
            data = json.load(handle)
        return data["timestamp_us"], data["source_frame_valid"], ref.duration_us

    def start(
        self,
        ref: HandPoseInputRef,
        calibration_id: str,
        intrinsics_sha256: str,
        fingerprint: str,
        config: dict[str, Any],
        *,
        inference_request_id: str,
    ) -> dict[str, Any]:
        identifier = str(uuid4())
        try:
            with self.engine.begin() as connection:
                connection.execute(
                    annotations.insert().values(
                        id=identifier,
                        dataset_item_id=str(ref.dataset_item_id),
                        source_revision_id=str(ref.source_revision_id),
                        video_stream_id=str(ref.video_stream_id),
                        video_sha256=ref.video_asset.sha256,
                        calibration_id=calibration_id,
                        intrinsics_sha256=intrinsics_sha256,
                        request_sha256=fingerprint,
                        config_json=config,
                        backend="local_grpc",
                        inference_request_id=inference_request_id,
                        status="submitting",
                        created_at=timestamp(),
                        updated_at=timestamp(),
                    )
                )
        except IntegrityError:
            raise HandPoseError("HAND_CONFLICT", "hand inference is already reserved") from None
        return self.get(identifier)

    def update(self, annotation_id: str, **values: Any) -> dict[str, Any]:
        with self.engine.begin() as connection:
            result = connection.execute(
                annotations.update()
                .where(
                    annotations.c.id == annotation_id,
                    annotations.c.status.not_in(("succeeded", "failed")),
                )
                .values(updated_at=timestamp(), **values)
            )
            if result.rowcount != 1:
                raise HandPoseError("HAND_TERMINAL", "hand inference is already terminal")
        return self.get(annotation_id)

    def save_zip(self, annotation_id: str, asset: Asset) -> dict[str, Any]:
        with self.engine.begin() as connection:
            register_asset(connection, asset)
            updated = connection.execute(
                annotations.update()
                .where(
                    annotations.c.id == annotation_id,
                    annotations.c.backend == "local_grpc",
                    annotations.c.status == "running",
                )
                .values(
                    status="result_ready",
                    raw_zip_asset_id=str(asset.id),
                    updated_at=timestamp(),
                )
            )
            if updated.rowcount != 1:
                raise HandPoseError("HAND_STATE_INVALID", "hand inference result is not ready")
        return self.get(annotation_id)

    def normalization(self, annotation_id: str, parser_version: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(db.normalizations).where(
                        db.normalizations.c.annotation_id == annotation_id,
                        db.normalizations.c.parser_version == parser_version,
                    )
                )
                .mappings()
                .one_or_none()
            )
            return dict(row) if row else None

    def publish_normalization(
        self,
        annotation_id: str,
        parser_version: str,
        asset: Asset,
        metadata: dict[str, Any],
    ) -> dict[str, Any]:
        with self.engine.begin() as connection:
            register_asset(connection, asset)
            connection.execute(
                db.normalizations.insert().values(
                    id=str(uuid4()),
                    annotation_id=annotation_id,
                    parser_version=parser_version,
                    artifact_id=str(asset.id),
                    metadata_json=metadata,
                    created_at=timestamp(),
                )
            )
            updated = connection.execute(
                annotations.update()
                .where(
                    annotations.c.id == annotation_id,
                    annotations.c.status == "result_ready",
                )
                .values(status="succeeded", error_code=None, updated_at=timestamp())
            )
            if updated.rowcount != 1:
                raise HandPoseError("HAND_STATE_INVALID", "hand inference result is not ready")
        result = self.normalization(annotation_id, parser_version)
        assert result is not None
        return result

    def evaluation(self, normalization_id: str, fingerprint: str) -> dict[str, Any] | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(db.evaluations).where(
                        db.evaluations.c.normalization_id == normalization_id,
                        db.evaluations.c.policy_sha256 == fingerprint,
                    )
                )
                .mappings()
                .one_or_none()
            )
            return dict(row) if row else None

    def publish_evaluation(
        self,
        normalization_id: str,
        fingerprint: str,
        policy: dict[str, Any],
        asset: Asset,
        summary: dict[str, Any],
    ) -> dict[str, Any]:
        with self.engine.begin() as connection:
            register_asset(connection, asset)
            connection.execute(
                db.evaluations.insert().values(
                    id=str(uuid4()),
                    normalization_id=normalization_id,
                    policy_sha256=fingerprint,
                    policy_json=policy,
                    artifact_id=str(asset.id),
                    created_at=timestamp(),
                    **summary,
                )
            )
        result = self.evaluation(normalization_id, fingerprint)
        assert result is not None
        return result
