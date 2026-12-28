"""Load only observations visible to the snapshot. Never follow a branch head."""

from typing import Any

from sqlalchemy import Connection

from egoflow.datasets.annotations.layers import FrameLayers, resolve_layers
from egoflow.persistence.common import rows


def snapshot_layers(
    c: Connection, snapshot: str, item: str | None = None
) -> dict[str, FrameLayers]:
    candidates = rows(
        c,
        """WITH RECURSIVE lineage(id) AS (
            SELECT :sid
            UNION
            SELECT p.parent_id FROM dataset_snapshot_parents p JOIN lineage l ON p.snapshot_id=l.id
        )
        SELECT x.item_id,i.action_id,a.auxiliary_asset_id AS pinned_sensors,
            h.clip_artifact_id AS selected_clip,n.artifact_id AS selected_native,
            m.artifact_id AS selected_model,native.artifact_id AS native,
            prior.clip_artifact_id AS adopted_clip
        FROM dataset_snapshot_items x JOIN dataset_version_items i ON i.id=x.item_id
        LEFT JOIN action_samples a ON a.id=i.action_id
        LEFT JOIN annotation_revisions h ON h.id=x.hand_id
        LEFT JOIN egodex_annotations n ON n.id=h.native_id
        LEFT JOIN hand_pose_normalizations m ON m.id=h.normalization_id
        LEFT JOIN egodex_annotations native ON native.video_stream_id=x.video_stream_id
        LEFT JOIN annotation_revisions prior ON prior.video_stream_id=x.video_stream_id
            AND prior.dataset_id=x.dataset_id AND prior.source_clip_id IS NOT NULL
            AND EXISTS (
                SELECT 1 FROM dataset_snapshot_items adopted
                WHERE adopted.snapshot_id IN (SELECT id FROM lineage)
                AND adopted.video_stream_id=x.video_stream_id AND adopted.hand_id=prior.id
            )
        WHERE x.snapshot_id=:sid AND (:item IS NULL OR x.item_id=:item)""",
        sid=snapshot,
        item=item,
    )
    return {row["item_id"]: _resolve(row) for row in candidates}


def _resolve(row: dict[str, Any]) -> FrameLayers:
    return resolve_layers(
        selected_clip=row["selected_clip"],
        selected_native=row["selected_native"],
        selected_model=row["selected_model"],
        native=row["native"],
        adopted_clip=row["adopted_clip"],
        logical=row["action_id"] is not None,
        pinned_sensors=row["pinned_sensors"],
    )
