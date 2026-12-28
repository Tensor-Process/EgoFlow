"""V1 manifest encoding and catalog bootstrap. Keep compatible with migration 0021."""

import hashlib
import json
from dataclasses import replace
from typing import Any
from uuid import uuid4

from sqlalchemy import Connection, text

from egoflow.datasets.versioning.merge import Manifest, Sample
from egoflow.persistence.common import rows, timestamp


def load(c: Connection, snapshot: str) -> Manifest:
    return {
        r.video_stream_id: Sample(
            r.item_id, r.hand_id, r.semantic_id, r.calibration_id, r.sample_name
        )
        for r in c.execute(
            text("""SELECT x.*,i.sample_name FROM dataset_snapshot_items x
                JOIN dataset_version_items i ON i.id=x.item_id
                WHERE x.snapshot_id=:id ORDER BY i.position"""),
            {"id": snapshot},
        )
    }


def digest(samples: Manifest) -> str:
    content = [[stream, s.hand, s.semantic, s.calibration] for stream, s in samples.items()]
    return hashlib.sha256(json.dumps(content, separators=(",", ":")).encode()).hexdigest()


def seal(
    c: Connection,
    dataset: str,
    version: str,
    samples: Manifest,
    parents: list[str],
    operation: str,
    message: str,
    *,
    source: str | None = None,
    request_id: str | None = None,
    request_sha256: str | None = None,
    created_at: str | None = None,
) -> str:
    """Insert the immutable header last. Deferred constraints prevent orphaned rows."""
    sid = str(uuid4())
    data = dict(
        dataset=dataset,
        id=sid,
        version=version,
        operation=operation,
        message=message,
        source=source,
        now=created_at or timestamp(),
        digest=digest(samples),
        key=request_id,
        request_sha256=request_sha256,
    )
    if samples:
        c.execute(
            text("""INSERT INTO dataset_snapshot_items
            (dataset_id,snapshot_id,item_id,video_stream_id,hand_id,semantic_id,calibration_id)
            VALUES (:dataset,:id,:item,:stream,:hand,:semantic,:calibration)"""),
            [
                dict(
                    dataset=dataset,
                    id=sid,
                    item=s.item_id,
                    stream=key,
                    hand=s.hand,
                    semantic=s.semantic,
                    calibration=s.calibration,
                )
                for key, s in samples.items()
            ],
        )
    for position, parent in enumerate(parents):
        c.execute(
            text("""INSERT INTO dataset_snapshot_parents
            (dataset_id,snapshot_id,parent_id,position) VALUES (:dataset,:id,:parent,:pos)"""),
            dict(data, parent=parent, pos=position),
        )
    c.execute(
        text("""INSERT INTO dataset_snapshots
        (id,dataset_id,snapshot_no,version_id,operation,message,created_at,manifest_sha256,
         source_id,request_id,request_sha256)
        SELECT :id,:dataset,coalesce(max(snapshot_no),0)+1,:version,:operation,:message,
        :now,:digest,:source,:key,:request_sha256 FROM dataset_snapshots
          WHERE dataset_id=:dataset"""),
        data,
    )
    return sid


def revision(
    c: Connection,
    dataset: str,
    stream: str,
    kind: str,
    *,
    native: str | None = None,
    normal: str | None = None,
    clip: str | None = None,
    camera: str | None = None,
    description: str | None = None,
    parent: str | None = None,
) -> str:
    # Independent branches that accept the same result share its identity.
    if normal or (description and not native and not clip):
        existing = c.scalar(
            text("""SELECT id FROM annotation_revisions
            WHERE dataset_id=:dataset AND video_stream_id=:stream AND kind=:kind
            AND native_id IS NULL AND clip_id IS NULL AND normalization_id IS :normal
            AND parent_id IS :parent AND description IS :description
            AND calibration_id IS :camera LIMIT 1"""),
            dict(
                dataset=dataset,
                stream=stream,
                kind=kind,
                normal=normal,
                parent=parent,
                description=description,
                camera=camera,
            ),
        )
        if existing:
            return str(existing)
    rid = str(uuid4())
    c.execute(
        text("""INSERT INTO annotation_revisions
        (id,dataset_id,video_stream_id,kind,native_id,normalization_id,clip_id,calibration_id,
         description,parent_id,created_at)
        VALUES
          (:id,:dataset,:stream,:kind,:native,:normal,:clip,:camera,:description,:parent,:now)"""),
        dict(
            id=rid,
            dataset=dataset,
            stream=stream,
            kind=kind,
            native=native,
            normal=normal,
            clip=clip,
            camera=camera,
            description=description,
            parent=parent,
            now=timestamp(),
        ),
    )
    return rid


def derive(c: Connection, dataset: str, version: str, previous: Manifest) -> Manifest:
    result: Manifest = {}
    for row in c.execute(
        text("""SELECT i.id,i.video_stream_id,n.id AS native,n.has_hand,
        json_extract(n.summary_json,'$.description') AS description,
        coalesce(n.calibration_id,(SELECT b.calibration_id FROM video_calibration_bindings b
          WHERE b.video_stream_id=i.video_stream_id AND NOT EXISTS (
          SELECT 1 FROM video_calibration_bindings x WHERE x.supersedes_id=b.id))) AS camera,
        clip.id AS clip,clip.description AS caption
        FROM dataset_version_items i LEFT JOIN egodex_annotations n ON
          n.video_stream_id=i.video_stream_id
        LEFT JOIN semantic_caption_clips clip ON clip.output_item_id=i.id
        WHERE i.dataset_version_id=:id ORDER BY i.position"""),
        dict(id=version),
    ):
        key = row.video_stream_id
        if key in previous:
            result[key] = replace(previous[key], item_id=row.id)
            continue
        hand = semantic = None
        if row.has_hand and row.camera:
            hand = revision(c, dataset, key, "hand", native=row.native, camera=row.camera)
        if row.clip or row.description:
            semantic = revision(
                c,
                dataset,
                key,
                "semantic",
                native=row.native,
                clip=row.clip,
                description=row.caption if row.clip else row.description,
            )
        result[key] = Sample(row.id, hand, semantic, row.camera)
    return result


def bootstrap(c: Connection, version: str, parent: str | None = None) -> str:
    v = rows(c, "SELECT * FROM dataset_versions WHERE id=:id", id=version)[0]
    dataset = v["dataset_id"]
    items = derive(c, dataset, version, load(c, parent) if parent else {})
    labels = {"import": "原始导入", "cleaning": "清洗结果", "semantic": "语义切片"}
    sid = seal(
        c,
        dataset,
        version,
        items,
        [parent] if parent else [],
        v["origin_kind"],
        labels[v["origin_kind"]],
        created_at=v["published_at"],
    )
    c.execute(
        text("""INSERT INTO dataset_branches(id,dataset_id,name,head_id,created_at)
      VALUES (:id,:dataset,'main',:sid,:now) ON CONFLICT(dataset_id,name)
      DO UPDATE SET head_id=:sid,revision=revision+1"""),
        dict(id=str(uuid4()), dataset=dataset, sid=sid, now=v["published_at"]),
    )
    return sid


def backfill(c: Connection) -> None:
    # Order by lineage, including older empty version numbers reused by cleaning.
    pending: dict[str, Any] = {
        v.id: v.source_version_id
        for v in c.exec_driver_sql(
            """SELECT id,source_version_id FROM dataset_versions WHERE publication_state='published'
        ORDER BY dataset_id,published_at,version_no"""
        )
    }
    done: dict[str, str] = {}
    while pending:
        ready = [key for key, parent in pending.items() if not parent or parent in done]
        if not ready:
            raise RuntimeError("invalid published dataset lineage")
        for key in ready:
            done[key] = bootstrap(c, key, done.get(pending.pop(key)))
