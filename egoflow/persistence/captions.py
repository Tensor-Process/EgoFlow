"""Immutable caption generations and parser-versioned semantic candidates."""

import json
from typing import Any
from uuid import uuid4

from sqlalchemy import text

from egoflow.connectors.storage.local import verified_open
from egoflow.core.captioning import CaptionManifest, CaptionNormalization, CaptionRequest
from egoflow.core.errors import JobError
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.contracts import Asset
from egoflow.persistence.annotation_assets import get_asset
from egoflow.persistence.common import timestamp
from egoflow.persistence.sqlite import metadata_engine


class CaptionRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)

    def close(self) -> None:
        self.engine.dispose()

    def generation(self, key: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = (
                c.execute(
                    text("SELECT * FROM caption_generations WHERE generation_key=:key"),
                    {"key": key},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def asset(self, identifier: str) -> Asset:
        with self.engine.connect() as c:
            return get_asset(c, identifier)

    def detail(self, identifier: str) -> dict[str, Any]:
        with self.engine.connect() as c:
            row = (
                c.execute(
                    text("SELECT * FROM caption_generations WHERE id=:id"), {"id": identifier}
                )
                .mappings()
                .first()
            )
            if row is None:
                raise JobError("JOB_NOT_FOUND", "caption generation not found")
            result = dict(row)
            result["input"] = json.loads(result.pop("request_json"))
            result["artifacts"] = json.loads(result.pop("artifacts_json"))
            result["normalizations"] = [
                {"id": r[0], "result": json.loads(r[1])}
                for r in c.execute(
                    text("""SELECT id,result_json
                FROM caption_normalizations WHERE generation_id=:id
                ORDER BY created_at,id LIMIT 100"""),
                    {"id": identifier},
                )
            ]
            raw = get_asset(c, result["artifacts"]["raw"])
        if raw.size_bytes > 16 * 1024**2:
            raise ValueError("caption raw asset exceeds result limit")
        with verified_open(raw) as handle:
            result["raw"] = handle.read().decode("utf-8")
        return result

    def durable_request(self, key: str) -> dict[str, Any] | None:
        with self.engine.connect() as c:
            row = (
                c.execute(
                    text("""SELECT * FROM model_inference_requests
                WHERE model_id='egocaptioner' AND status='succeeded'
                AND json_extract(config_json,'$.generation_key')=:key
                ORDER BY finished_at,id LIMIT 1"""),
                    {"key": key},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def save_generation(
        self,
        manifest: CaptionManifest,
        request: CaptionRequest,
        durable_manifest: Asset,
        assets: dict[str, Asset],
    ) -> dict[str, Any]:
        with self.engine.begin() as c:
            c.execute(
                text("""INSERT INTO caption_generations
                (id,generation_key,request_id,manifest_asset_id,request_json,artifacts_json,
                 generation_status,created_at) VALUES (:id,:key,:request,:manifest,:input,:assets,
                 :status,:now) ON CONFLICT(generation_key) DO NOTHING"""),
                dict(
                    id=str(uuid4()),
                    key=manifest.generation_key,
                    request=manifest.request_id,
                    manifest=str(durable_manifest.id),
                    input=request.model_dump_json(),
                    assets=json.dumps({name: str(a.id) for name, a in assets.items()}),
                    status=manifest.generation_status,
                    now=timestamp(),
                ),
            )
        result = self.generation(manifest.generation_key)
        assert result is not None
        return result

    def save_normalization(self, generation_id: str, result: CaptionNormalization) -> str:
        identifier = str(uuid4())
        with self.engine.begin() as c:
            saved = c.execute(
                text("""INSERT INTO caption_normalizations
                (id,generation_id,normalization_key,parser_version,result_json,created_at)
                VALUES (:id,:generation,:key,:version,:result,:now)
                ON CONFLICT(normalization_key) DO NOTHING"""),
                dict(
                    id=identifier,
                    generation=generation_id,
                    key=result.normalization_key,
                    version=result.parser_version,
                    result=result.model_dump_json(),
                    now=timestamp(),
                ),
            )
            if saved.rowcount:
                for segment in result.segments:
                    c.execute(
                        text("""INSERT INTO caption_segments
                        (normalization_id,position,start_us,end_us,description)
                        VALUES (:id,:position,:start,:end,:description)"""),
                        dict(
                            id=identifier,
                            position=segment.position,
                            start=segment.source_start_us,
                            end=segment.source_end_us,
                            description=segment.description,
                        ),
                    )
            else:
                identifier = c.execute(
                    text("""SELECT id FROM caption_normalizations
                    WHERE normalization_key=:key"""),
                    {"key": result.normalization_key},
                ).scalar_one()
        return identifier
