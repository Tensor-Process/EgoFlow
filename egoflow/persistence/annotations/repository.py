"""Snapshot-scoped timeline queries and atomic edit receipts."""

import json
from dataclasses import replace

from sqlalchemy import Connection, Engine, text

from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.episodes import episode_labels
from egoflow.datasets.annotations.model import (
    AnnotationScope,
    AnnotationState,
    CandidateMember,
    EditPlan,
    PreviewSource,
    SaveEdits,
    SaveResult,
    Segment,
)
from egoflow.datasets.annotations.timeline import MANUAL_POLICY
from egoflow.datasets.contracts import Asset
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.persistence.annotation_assets import get_asset
from egoflow.persistence.annotations.storage import resolve_scope, scope_id, selected, store_set
from egoflow.persistence.common import acquire_writer, rows, timestamp
from egoflow.persistence.versioning import history, manifests


def _state(
    c: Connection, dataset: str, snapshot: str, item: str
) -> tuple[AnnotationState, history.Record]:
    row = history.one(
        c,
        """SELECT x.*,a.description,i.sample_name,i.action_id,v.version_no
        FROM dataset_snapshot_items x JOIN dataset_version_items i ON i.id=x.item_id
        JOIN dataset_versions v ON v.id=i.dataset_version_id
        LEFT JOIN annotation_revisions a ON a.id=x.semantic_id
        WHERE x.dataset_id=:d AND x.snapshot_id=:s AND x.item_id=:i""",
        d=dataset,
        s=snapshot,
        i=item,
    )
    return AnnotationState(
        scope=resolve_scope(c, item, row["segment_set_id"]),
        semantic_id=row["semantic_id"],
        description=row["description"],
        segment_set_id=row["segment_set_id"],
        segments=selected(c, row["segment_set_id"]),
    ), row


# A proposal is meaningful only for its original dataset, input snapshot and member.
# Share the join between the index and per-member reads so the two cannot drift.
_CANDIDATES = """
    FROM semantic_caption_samples s JOIN dataset_task_outputs o ON o.task_id=s.task_id
    JOIN dataset_snapshot_items x ON x.dataset_id=o.dataset_id
        AND x.snapshot_id=o.input_id AND x.item_id=s.input_item_id
    JOIN dataset_version_items i ON i.id=x.item_id
    LEFT JOIN semantic_sample_results r ON r.task_id=s.task_id AND r.input_item_id=x.item_id
    LEFT JOIN annotation_revisions h ON h.id=x.hand_id
    LEFT JOIN annotation_revisions a ON a.id=r.candidate_overview_id
    WHERE o.dataset_id=:dataset AND o.input_id=:snapshot AND s.task_id=:task
      AND s.status='completed' AND (r.task_id IS NOT NULL OR EXISTS (
        SELECT 1 FROM semantic_caption_clips k JOIN semantic_caption_tasks t ON t.id=k.task_id
        WHERE k.task_id=s.task_id AND k.input_item_id=s.input_item_id
          AND t.status IN ('paused','terminated') AND o.result_id IS NULL))
"""


def _candidate(
    c: Connection, dataset: str, snapshot: str, item: str, task: str, base: AnnotationState
) -> AnnotationState:
    row = history.one(
        c,
        """SELECT r.task_id,r.segment_decision,r.candidate_set_id,
        r.candidate_overview_id,a.description"""
        + _CANDIDATES
        + " AND x.item_id=:item",
        dataset=dataset,
        snapshot=snapshot,
        task=task,
        item=item,
    )
    if row["task_id"] is None:
        # Unpublished physical clips use the input video clock. Keep the input
        # instruction and project only this run's completed actions, without a commit.
        clips = rows(
            c,
            """SELECT id,start_us,end_us,description,needs_review FROM semantic_caption_clips
            WHERE task_id=:task AND input_item_id=:item""",
            task=task,
            item=item,
        )
        segments = (
            Segment(
                segment_id=k["id"],
                revision_id=k["id"],
                track="main",
                start_us=max(k["start_us"], base.scope.start_us) - base.scope.start_us,
                end_us=min(k["end_us"], base.scope.end_us) - base.scope.start_us,
                description=k["description"],
                review_state="needs_review" if k["needs_review"] else "unreviewed",
                origin="legacy_clip",
            )
            for k in clips
            if k["start_us"] < base.scope.end_us and k["end_us"] > base.scope.start_us
        )
        return base.model_copy(
            update={
                "segment_set_id": None,
                "segments": episode_labels(segments, base.scope.duration_us),
            }
        )
    # Unrequested layers stay pinned to the input. Show actual proposals even
    # when a protected manual revision will prevent their automatic adoption.
    updates: dict[str, object] = {}
    if row["segment_decision"] != "keep":
        z = row["candidate_set_id"]
        updates.update(segment_set_id=z, segments=selected(c, z))
    if row["candidate_overview_id"]:
        updates.update(semantic_id=row["candidate_overview_id"], description=row["description"])
    return base.model_copy(update=updates)


class AnnotationRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def media(self, dataset: str, snapshot: str, item: str) -> tuple[Asset, int, AnnotationScope]:
        with self.engine.connect() as c:
            row = history.one(
                c,
                """SELECT s.asset_id, s.locator_json,x.segment_set_id FROM dataset_snapshot_items x
                JOIN streams s ON s.id=x.video_stream_id
                WHERE x.dataset_id=:d AND x.snapshot_id=:s AND x.item_id=:i""",
                d=dataset,
                s=snapshot,
                i=item,
            )
            return (
                get_asset(c, row["asset_id"]),
                json.loads(row["locator_json"]).get("track_index", 0),
                resolve_scope(c, item, row["segment_set_id"]),
            )

    def load_for_edit(self, dataset: str, snapshot: str, item: str) -> AnnotationState:
        with self.engine.connect() as c:
            state, row = _state(c, dataset, snapshot, item)
            if row["action_id"]:
                raise GalleryError(
                    "ACTION_SAMPLE", "请在动作样本详情中修订描述，或回到父任务修改区间"
                )
            return state

    def candidates(self, dataset: str, snapshot: str, task: str) -> list[CandidateMember]:
        with self.engine.connect() as c:
            return [
                CandidateMember.model_validate(member)
                for member in rows(
                    c,
                    "SELECT x.item_id,h.normalization_id" + _CANDIDATES + " ORDER BY i.position",
                    dataset=dataset,
                    snapshot=snapshot,
                    task=task,
                )
            ]

    def preview(
        self, dataset: str, snapshot: str, item: str, candidate_task_id: str | None = None
    ) -> PreviewSource:
        with self.engine.connect() as c:
            state, row = _state(c, dataset, snapshot, item)
            if candidate_task_id is not None:
                state = _candidate(c, dataset, snapshot, item, candidate_task_id, state)
        return PreviewSource(
            state=state,
            version_no=row["version_no"],
            sample_name=row["sample_name"],
            hand_id=row["hand_id"],
            calibration_id=row["calibration_id"],
        )

    def commit(
        self, dataset: str, command: SaveEdits, base: AnnotationState, plan: EditPlan
    ) -> SaveResult:
        signature = content_digest(command.model_dump(mode="json"))
        with self.engine.begin() as c:
            acquire_writer(c)
            prior = rows(
                c,
                """SELECT * FROM annotation_edit_receipts
                WHERE dataset_id=:d AND request_id=:key""",
                d=dataset,
                key=command.request_id,
            )
            if prior:
                saved = prior[0]
                if saved["request_sha256"] != signature:
                    raise GalleryError("REQUEST_CONFLICT", "请求编号已被使用")
                changed = saved["result_snapshot_id"] != command.snapshot_id
                return SaveResult(
                    snapshot_id=saved["result_snapshot_id"],
                    changed=changed,
                    revision=command.revision + int(changed),
                    created_ids=json.loads(saved["created_ids_json"]),
                )
            if c.scalar(
                text("SELECT 1 FROM dataset_snapshots WHERE dataset_id=:d AND request_id=:k"),
                dict(d=dataset, k=command.request_id),
            ):
                raise GalleryError("REQUEST_CONFLICT", "请求编号已被使用")
            history.branch(c, dataset, command)
            sid = command.snapshot_id
            snapshot = history.snapshot(c, dataset, sid)
            items = manifests.load(c, sid)
            stream = base.scope.reference_stream_id
            member = items[stream]
            if (
                member.item_id != command.item_id
                or member.segments != command.expected_segment_set_id
            ):
                raise GalleryError("REVISION_CONFLICT", "成员或区间方案已变化")
            updated = member
            if base.description != plan.description:
                rid = manifests.revision(
                    c,
                    dataset,
                    stream,
                    "semantic",
                    description=plan.description,
                    parent=member.semantic,
                )
                updated = replace(updated, semantic=rid)
            if plan.segments != base.segments:
                z = store_set(
                    c,
                    scope_id(c, dataset, base.scope),
                    base.scope.duration_us,
                    member.segments,
                    plan.segments,
                    actor="local:editor",
                    policy=MANUAL_POLICY,
                )
                updated = replace(updated, segments=z)
            if updated != member:
                items[stream] = updated
                sid = manifests.seal(
                    c,
                    dataset,
                    snapshot["version_id"],
                    items,
                    [sid],
                    "edit",
                    command.message,
                    request_id=command.request_id,
                    request_sha256=signature,
                )
                history.advance(c, dataset, command, sid)
            c.execute(
                text("""INSERT INTO annotation_edit_receipts
                (dataset_id,request_id,request_sha256,base_snapshot_id,result_snapshot_id,created_ids_json,created_at)
                VALUES (:d,:k,:sig,:base,:result,:created,:now)"""),
                dict(
                    d=dataset,
                    k=command.request_id,
                    sig=signature,
                    base=command.snapshot_id,
                    result=sid,
                    created=json.dumps(plan.created_ids),
                    now=timestamp(),
                ),
            )
            return SaveResult(
                snapshot_id=sid,
                revision=command.revision + int(updated != member),
                changed=updated != member,
                created_ids=plan.created_ids,
            )
