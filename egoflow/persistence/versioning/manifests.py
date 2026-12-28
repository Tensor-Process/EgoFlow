"""Runtime snapshot codec. The original V1 bootstrap remains frozen for migration 0021."""

import hashlib
import json
from uuid import uuid4

from sqlalchemy import Connection, text

from egoflow.datasets.versioning.merge import Manifest, Sample
from egoflow.persistence.common import timestamp
from egoflow.persistence.versioning.initial_v1 import derive as derive
from egoflow.persistence.versioning.initial_v1 import digest as digest_v1
from egoflow.persistence.versioning.initial_v1 import revision as revision


def load(c: Connection, snapshot: str) -> Manifest:
    return {
        (r.action_id or r.video_stream_id): Sample(
            r.item_id,
            r.hand_id,
            r.semantic_id,
            r.calibration_id,
            r.sample_name,
            r.segment_set_id,
            r.video_stream_id if r.action_id else None,
        )
        for r in c.execute(
            text("""SELECT x.*,i.sample_name,i.action_id FROM dataset_snapshot_items x
                JOIN dataset_version_items i ON i.id=x.item_id
                WHERE x.snapshot_id=:id ORDER BY i.position"""),
            {"id": snapshot},
        )
    }


def digest(samples: Manifest, encoding: int) -> str:
    if encoding == 1:
        if any(s.segments or s.source_stream for s in samples.values()):
            raise ValueError("V1 cannot represent segment selections")
        return digest_v1(samples)
    if encoding != 2:
        raise ValueError("unknown manifest version")
    content = [2, [[k, s.hand, s.semantic, s.calibration, s.segments] for k, s in samples.items()]]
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
    encoding = 2 if any(s.segments is not None or s.source_stream for s in samples.values()) else 1
    data = dict(
        encoding=encoding,
        dataset=dataset,
        id=sid,
        version=version,
        operation=operation,
        message=message,
        source=source,
        now=created_at or timestamp(),
        digest=digest(samples, encoding),
        key=request_id,
        request_sha256=request_sha256,
    )
    if samples:
        c.execute(
            text("""INSERT INTO dataset_snapshot_items
            (dataset_id,snapshot_id,item_id,video_stream_id,hand_id,semantic_id,calibration_id,segment_set_id)
            VALUES (:dataset,:id,:item,:stream,:hand,:semantic,:calibration,:segments)"""),
            [
                dict(
                    dataset=dataset,
                    id=sid,
                    item=s.item_id,
                    stream=s.source_stream or key,
                    hand=s.hand,
                    semantic=s.semantic,
                    calibration=s.calibration,
                    segments=s.segments,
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
         source_id,request_id,request_sha256,manifest_version)
        SELECT :id,:dataset,coalesce(max(snapshot_no),0)+1,:version,:operation,:message,
        :now,:digest,:source,:key,:request_sha256,:encoding FROM dataset_snapshots
          WHERE dataset_id=:dataset"""),
        data,
    )
    return sid
