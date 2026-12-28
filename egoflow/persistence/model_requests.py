"""Fenced local inference journal; immutable successful results outlive workers."""

import json
from typing import Any, Literal
from uuid import uuid4

from sqlalchemy import text

from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.contracts import Asset
from egoflow.persistence.annotation_assets import register_asset
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.sqlite import metadata_engine


class ModelRequestRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)

    def close(self) -> None:
        self.engine.dispose()

    def queue(
        self,
        *,
        task_id: str,
        run_id: str,
        server_id: str,
        model_id: str,
        model_revision: str,
        inputs: dict[str, Any],
        config: dict[str, Any],
        task_type: Literal[
            "hand_annotation", "semantic_annotation", "cleaning"
        ] = "hand_annotation",
    ) -> str:
        identifier, now = str(uuid4()), timestamp()
        with self.engine.begin() as c:
            c.execute(
                text("""INSERT INTO model_inference_requests
                (id,task_type,task_id,run_id,server_instance_id,model_id,model_revision,
                input_json,config_json,request_sha256,status,created_at,updated_at)
                VALUES (:id,:task_type,:task,:run,:server,:model,:revision,
                :inputs,:config,:sha,'queued',:now,:now)"""),
                dict(
                    id=identifier,
                    task_type=task_type,
                    task=task_id,
                    run=run_id,
                    server=server_id,
                    model=model_id,
                    revision=model_revision,
                    inputs=json.dumps(inputs),
                    config=json.dumps(config),
                    sha=content_digest(dict(inputs=inputs, config=config)),
                    now=now,
                ),
            )
        return identifier

    def start(self, identifier: str, instance_id: str, gpu_uuid: str) -> None:
        with self.engine.begin() as c:
            c.execute(
                text("""UPDATE model_inference_requests SET status='running',
                model_instance_id=:instance,gpu_uuid=:gpu,started_at=:now,updated_at=:now
                WHERE id=:id AND status='queued'"""),
                dict(
                    id=identifier,
                    instance=instance_id,
                    gpu=gpu_uuid,
                    now=timestamp(),
                ),
            )

    def complete(
        self,
        identifier: str,
        manifest: Asset,
        archive: Asset | None = None,
        *,
        artifacts: tuple[Asset, ...] = (),
    ) -> None:
        with self.engine.begin() as c:
            register_asset(c, manifest)
            for asset in artifacts + ((archive,) if archive is not None else ()):
                register_asset(c, asset)
            c.execute(
                text("""UPDATE model_inference_requests SET status='succeeded',
                result_manifest_asset_id=:asset,finished_at=:now,updated_at=:now
                WHERE id=:id AND status='running'"""),
                dict(
                    id=identifier,
                    asset=str(manifest.id),
                    now=timestamp(),
                ),
            )

    def fail(self, identifier: str, code: str, detail: str) -> None:
        with self.engine.begin() as c:
            c.execute(
                text("""UPDATE model_inference_requests SET status='failed',
                error_code=:code,error_detail=:detail,finished_at=:now,updated_at=:now
                WHERE id=:id AND status IN ('queued','running')"""),
                dict(
                    id=identifier,
                    code=code,
                    detail=detail,
                    now=timestamp(),
                ),
            )

    def interrupt_run(
        self,
        task_id: str,
        run_id: str,
        code: str,
        *,
        task_type: Literal[
            "hand_annotation", "semantic_annotation", "cleaning"
        ] = "hand_annotation",
    ) -> None:
        with self.engine.begin() as c:
            c.execute(
                text("""UPDATE model_inference_requests SET status='interrupted',
                error_code=:code,finished_at=:now,updated_at=:now WHERE task_id=:task
                AND run_id=:run AND task_type=:task_type
                AND status IN ('queued','running')"""),
                dict(
                    task=task_id,
                    run=run_id,
                    code=code,
                    task_type=task_type,
                    now=timestamp(),
                ),
            )

    def get(self, identifier: str) -> dict[str, Any]:
        with self.engine.connect() as c:
            return rows(c, "SELECT * FROM model_inference_requests WHERE id=:id", id=identifier)[0]
