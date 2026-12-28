"""Dataset-scoped queries and atomic operations on the branch head."""

import json
from dataclasses import replace
from typing import Any
from uuid import uuid4

from sqlalchemy import Connection, text

from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.versioning.contracts import BranchCreate, BranchUpdate, Release, Target
from egoflow.datasets.versioning.merge import Manifest
from egoflow.persistence.annotations.statistics import snapshot_counts
from egoflow.persistence.common import rows, timestamp

Record = dict[str, Any]


def one(c: Connection, sql: str, **params: Any) -> Record:
    found = rows(c, sql, **params)
    if not found:
        raise GalleryError("HISTORY_NOT_FOUND", "未找到指定数据集、分支或快照")
    return found[0]


def snapshot(c: Connection, dataset: str, sid: str) -> Record:
    return one(
        c, "SELECT * FROM dataset_snapshots WHERE dataset_id=:d AND id=:id", d=dataset, id=sid
    )


def branch(c: Connection, dataset: str, target: Target, *, allow_archived: bool = False) -> Record:
    row = one(
        c,
        "SELECT * FROM dataset_branches WHERE dataset_id=:d AND id=:id",
        d=dataset,
        id=target.branch_id,
    )
    if (row["archived"] and not allow_archived) or (row["head_id"], row["revision"]) != (
        target.snapshot_id,
        target.revision,
    ):
        raise GalleryError("HEAD_MOVED", "目标分支已变化，请刷新并重新比较")
    return row


def advance(c: Connection, dataset: str, target: Target, sid: str) -> None:
    changed = c.execute(
        text("""UPDATE dataset_branches SET head_id=:sid,revision=revision+1
        WHERE dataset_id=:dataset AND id=:branch_id AND head_id=:snapshot_id
        AND revision=:revision AND archived=0"""),
        dict(target.model_dump(), sid=sid, dataset=dataset),
    )
    if changed.rowcount != 1:
        raise GalleryError("HEAD_MOVED", "目标分支已变化，请重新比较")


def create_branch(c: Connection, dataset: str, spec: BranchCreate) -> Record:
    snapshot(c, dataset, spec.snapshot_id)
    bid = str(uuid4())
    c.execute(
        text("""INSERT INTO dataset_branches(id,dataset_id,name,head_id,created_at)
        VALUES (:id,:dataset,:name,:snapshot_id,:now)"""),
        dict(spec.model_dump(), id=bid, dataset=dataset, now=timestamp()),
    )
    return {"id": bid, "head_id": spec.snapshot_id}


def update_branch(c: Connection, dataset: str, spec: BranchUpdate) -> Record:
    current = branch(c, dataset, spec, allow_archived=True)
    if current["name"] == "main":
        raise GalleryError("PROTECTED_BRANCH", "主分支不能重命名或归档")
    c.execute(
        text("""UPDATE dataset_branches SET name=coalesce(:name,name),
        archived=coalesce(:archived,archived),revision=revision+1 WHERE id=:branch_id"""),
        spec.model_dump(),
    )
    return {"id": spec.branch_id}


def release(c: Connection, dataset: str, spec: Release) -> Record:
    snapshot(c, dataset, spec.snapshot_id)
    rid = str(uuid4())
    c.execute(
        text("""INSERT INTO dataset_releases
        (id,dataset_id,name,snapshot_id,message,created_at)
        VALUES (:id,:dataset,:name,:snapshot_id,:message,:now)"""),
        dict(spec.model_dump(), id=rid, dataset=dataset, now=timestamp()),
    )
    return {"id": rid}


def graph(c: Connection, dataset: str) -> dict[str, list[str]]:
    parents: dict[str, list[str]] = {}
    for r in c.execute(
        text("""SELECT snapshot_id,parent_id FROM dataset_snapshot_parents
                              WHERE dataset_id=:d ORDER BY position"""),
        dict(d=dataset),
    ):
        parents.setdefault(r.snapshot_id, []).append(r.parent_id)
    return parents


def overview(c: Connection, dataset: str) -> Record:
    info = one(
        c, "SELECT id,name,format_type FROM datasets WHERE id=:d AND deleted_at IS NULL", d=dataset
    )
    parents = graph(c, dataset)
    snapshots = rows(
        c,
        """SELECT s.*,v.version_no,v.total_count AS sample_count
        FROM dataset_snapshots s JOIN dataset_versions v ON v.id=s.version_id
        WHERE s.dataset_id=:d ORDER BY s.snapshot_no DESC""",
        d=dataset,
    )
    totals = snapshot_counts(c, (s["id"] for s in snapshots))
    for s in snapshots:
        s.update(totals[s["id"]].model_dump())
        s["parents"] = parents.get(s["id"], [])
    return dict(
        info,
        snapshots=snapshots,
        branches=rows(
            c,
            "SELECT * FROM dataset_branches WHERE dataset_id=:d ORDER BY name!='main',created_at",
            d=dataset,
        ),
        releases=rows(
            c,
            "SELECT * FROM dataset_releases WHERE dataset_id=:d ORDER BY created_at DESC",
            d=dataset,
        ),
        tasks=rows(
            c,
            "SELECT * FROM dataset_task_outputs WHERE dataset_id=:d ORDER BY created_at DESC",
            d=dataset,
        ),
        plans=rows(
            c,
            """SELECT id,spec,created_at FROM dataset_merge_plans WHERE dataset_id=:d
                        AND result_id IS NULL AND cancelled=0 ORDER BY created_at DESC""",
            d=dataset,
        ),
    )


def task_history(c: Connection, task: str, dataset: str) -> Record | None:
    """Unchanged runs point to the input snapshot, even with a new output sample set."""
    matches = rows(
        c,
        """SELECT d.name AS dataset_name,t.branch_id,b.name AS branch_name,
        t.input_id,i.snapshot_no AS input_no,t.result_id,r.snapshot_no AS result_no,t.state
        FROM dataset_task_outputs t JOIN datasets d ON d.id=t.dataset_id
        JOIN dataset_branches b ON b.id=t.branch_id AND b.dataset_id=t.dataset_id
        JOIN dataset_snapshots i ON i.id=t.input_id AND i.dataset_id=t.dataset_id
        LEFT JOIN dataset_snapshots r ON r.id=t.result_id AND r.dataset_id=t.dataset_id
        WHERE t.task_id=:task AND t.dataset_id=:dataset""",
        task=task,
        dataset=dataset,
    )
    return matches[0] if matches else None


def hand_task_version(c: Connection, task: str, version: str) -> Record:
    """Keep a task on its own result even after its target branch advances."""
    matches = rows(
        c,
        """SELECT v.dataset_id,v.version_no,d.name AS dataset_name,
        s.id AS snapshot_id,s.snapshot_no,b.name AS branch_name,o.state
        FROM hand_annotation_tasks t JOIN dataset_versions v ON v.id=t.version_id
        JOIN datasets d ON d.id=v.dataset_id
        LEFT JOIN dataset_task_outputs o ON o.task_id=t.id AND o.kind='hand'
        LEFT JOIN dataset_snapshots s ON s.id=coalesce(o.result_id,o.input_id)
          AND s.version_id=t.version_id AND s.dataset_id=o.dataset_id
        LEFT JOIN dataset_branches b ON b.id=o.branch_id AND b.dataset_id=o.dataset_id
        WHERE t.id=:task AND t.version_id=:version""",
        task=task,
        version=version,
    )
    if not matches:
        raise GalleryError("HAND_TASK_NOT_FOUND", "任务与数据集版本不匹配")
    row = matches[0]
    version_info = {key: row.pop(key) for key in ("dataset_id", "version_no", "dataset_name")}
    return {**version_info, "task_snapshot": row if row["snapshot_id"] else None}


def samples(
    c: Connection,
    dataset: str,
    sid: str,
    offset: int = 0,
    limit: int = -1,
    stream: str | None = None,
    *,
    item_ids: list[str] | None = None,
) -> list[Record]:
    snapshot(c, dataset, sid)
    # Only the base frame is shared across snapshots. Resolve overlays from the
    # selected annotation, never from the stream's mutable active hand binding.
    items = rows(
        c,
        """SELECT x.*,z.segment_count,z.covered_us,coalesce(z.gap_count,1) AS gap_count,
        i.sample_name,i.position,i.origin_item_id,
        s.asset_id AS video_asset_id,
        a.sha256 AS video_sha256,p.base_thumbnail_id,native.summary_json,
        CASE WHEN h.source_clip_id IS NOT NULL THEN
          CASE WHEN ca.availability='available' THEN h.id END
          WHEN n.draw_state='drawn' AND na.availability='available' THEN n.id
          WHEN h.normalization_id IS NOT NULL THEN (
            SELECT r.id FROM video_thumbnail_renders r
            JOIN assets ra ON ra.id=r.thumbnail_asset_id AND ra.availability='available'
            WHERE r.video_stream_id=x.video_stream_id AND r.kind='hand'
              AND r.hand_normalization_id=h.normalization_id AND r.calibration_id=x.calibration_id
              AND r.status='ready' AND r.draw_state='drawn'
            ORDER BY r.created_at DESC,r.id DESC LIMIT 1)
        END AS hand_thumbnail_id,
        h.native_id AS native_hand_id,h.normalization_id,
        coalesce(h.clip_artifact_id,n.artifact_id,m.artifact_id) AS hand_asset_id,
        h.parent_id AS parent_hand_id,
        t.native_id AS native_semantic_id,t.clip_id,t.description,
        coalesce(act.start_us,clip.start_us) AS start_us,
        coalesce(act.end_us,clip.end_us) AS end_us,
        coalesce(act.parent_item_id,clip.input_item_id) AS input_item_id,
        i.action_id,act.parent_snapshot_id,act.segment_set_id AS parent_set_id,
        act.revision_id AS action_revision_id,act.first_frame,act.stop_frame,act.first_pts_us,
        act.auxiliary_asset_id,seg.segment_id,seg.track AS action_track,
        seg.description AS original_action,par.description AS parent_description,
        pi.position AS parent_position
        FROM dataset_snapshot_items x JOIN dataset_version_items i ON i.id=x.item_id
        JOIN streams s ON s.id=x.video_stream_id JOIN assets a ON a.id=s.asset_id
        LEFT JOIN segment_set_revisions z ON z.id=x.segment_set_id
        LEFT JOIN video_preview_bindings p ON p.video_stream_id=x.video_stream_id
        LEFT JOIN egodex_annotations native ON native.video_stream_id=x.video_stream_id
        LEFT JOIN annotation_revisions h ON h.id=x.hand_id
        LEFT JOIN assets ca ON ca.id=h.clip_thumbnail_id
        LEFT JOIN hand_pose_normalizations m ON m.id=h.normalization_id
        LEFT JOIN egodex_annotations n ON n.id=h.native_id
        LEFT JOIN assets na ON na.id=n.thumbnail_asset_id
        LEFT JOIN annotation_revisions t ON t.id=x.semantic_id
        LEFT JOIN semantic_caption_clips clip ON clip.video_stream_id=x.video_stream_id
        LEFT JOIN action_samples act ON act.id=i.action_id
        LEFT JOIN segment_revisions seg ON seg.id=act.revision_id
        LEFT JOIN dataset_version_items pi ON pi.id=act.parent_item_id
        LEFT JOIN dataset_snapshot_items px ON px.snapshot_id=act.parent_snapshot_id
          AND px.item_id=pi.id
        LEFT JOIN annotation_revisions par ON par.id=px.semantic_id
        WHERE x.snapshot_id=:id AND (:stream IS NULL OR
          coalesce(i.action_id,x.video_stream_id)=:stream)
          AND (:items IS NULL OR x.item_id IN (SELECT value FROM json_each(:items)))
          ORDER BY i.position LIMIT :limit OFFSET :offset""",
        id=sid,
        limit=limit,
        offset=offset,
        stream=stream,
        items=json.dumps(item_ids) if item_ids is not None else None,
    )
    for item in items:
        summary = item.pop("summary_json")
        item["egodex"] = json.loads(summary) if summary else None
        if item["action_id"]:
            item["egodex"] = None
            item["base_thumbnail_id"] = item["hand_thumbnail_id"] = None
        else:
            for key in (
                "action_id",
                "parent_snapshot_id",
                "parent_set_id",
                "action_revision_id",
                "first_frame",
                "stop_frame",
                "first_pts_us",
                "auxiliary_asset_id",
                "segment_id",
                "action_track",
                "original_action",
                "parent_description",
                "parent_position",
            ):
                item.pop(key)
    return items


def materialize(c: Connection, dataset: str, version: str, items: Manifest) -> tuple[str, Manifest]:
    """Only set changes need a new physical version. Copy references, never video bytes."""
    vid, now = str(uuid4()), timestamp()
    c.execute(
        text("""INSERT INTO dataset_versions
        (id,dataset_id,version_no,created_at,origin_kind,publication_state,source_version_id,stage)
        SELECT :id,:d,max(version_no)+1,:now,'merge','building',:source,'merging'
        FROM dataset_versions WHERE dataset_id=:d"""),
        dict(id=vid, d=dataset, now=now, source=version),
    )
    result: Manifest = {}

    for index, (key, sample) in enumerate(items.items()):
        item = str(uuid4())
        c.execute(
            text("""INSERT INTO dataset_version_items
            (id,dataset_version_id,source_revision_id,recording_id,video_stream_id,
            sample_name,position,created_at,origin_item_id,action_id)
            SELECT :id,:v,source_revision_id,recording_id,video_stream_id,sample_name,:position,
            :now,id,action_id FROM dataset_version_items WHERE id=:origin"""),
            dict(id=item, v=vid, position=index, now=now, origin=sample.item_id),
        )
        result[key] = replace(sample, item_id=item)
    c.execute(
        text("""UPDATE dataset_versions SET publication_state='published',published_at=:now,
        total_count=:n,completed_count=:n,stage='completed' WHERE id=:id"""),
        dict(id=vid, now=now, n=len(items)),
    )
    return vid, result


def add_targets(c: Connection, versions: list[Record]) -> None:
    """Attach available branch heads and fork points in one query."""
    by_version = {v["id"]: v for v in versions}
    for v in versions:
        v["targets"] = []
    for row in rows(
        c,
        """SELECT s.version_id,s.id AS snapshot_id,s.snapshot_no,
        b.id AS branch_id,b.name,b.revision FROM dataset_snapshots s
        LEFT JOIN dataset_branches b ON b.head_id=s.id AND b.archived=0
        ORDER BY b.id IS NULL,b.name!='main',s.snapshot_no DESC""",
    ):
        version = by_version.get(row.pop("version_id"))
        if version is not None and not version.get("actions"):
            version["targets"].append(row)
