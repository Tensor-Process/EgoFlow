"""Short gallery transactions and paginated projections; never decodes media."""

import base64
import json
import logging
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, text

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.preview_contracts import (
    DatasetCreate,
    DatasetRename,
    DatasetSamplePage,
    GalleryError,
    HandTrack,
)
from egoflow.persistence.annotation_assets import get_asset
from egoflow.persistence.annotations.statistics import snapshot_counts
from egoflow.persistence.common import acquire_writer
from egoflow.persistence.common import rows as rows
from egoflow.persistence.common import timestamp as timestamp
from egoflow.persistence.dataset_delete import BUSY_DATASETS, BUSY_REASON, delete_dataset
from egoflow.persistence.sqlite import metadata_engine, require_current_schema
from egoflow.persistence.versioning.history import hand_task_version
from egoflow.persistence.versioning.initial_v1 import bootstrap


class GalleryRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.export_root = settings.assets_directory / "exports"
        self.engine = metadata_engine(settings)
        with self.engine.connect() as c:
            require_current_schema(c)

    def close(self) -> None:
        self.engine.dispose()

    def create(self, request: DatasetCreate) -> dict[str, Any]:
        identifier, version, now = str(uuid4()), str(uuid4()), timestamp()
        with self.engine.begin() as c:
            # The existence check shares the INSERT's writer lock, so concurrent
            # create/rename requests cannot both claim the same active name.
            created = c.execute(
                text("""INSERT INTO datasets(id,name,format_type,created_at,updated_at)
                SELECT :id,:name,:format,:now,:now WHERE NOT EXISTS (
                SELECT 1 FROM datasets WHERE deleted_at IS NULL AND trim(name)=:name)
                RETURNING id"""),
                {
                    "id": identifier,
                    "name": request.name.strip(),
                    "format": request.format_type,
                    "now": now,
                },
            ).first()
            if not created:
                raise GalleryError("DATASET_NAME_EXISTS", "数据集名称已存在，请重新命名")
            c.execute(
                text("""INSERT INTO dataset_versions
                (id,dataset_id,version_no,import_status,created_at)
                VALUES (:id,:dataset,1,'created',:now)"""),
                {"id": version, "dataset": identifier, "now": now},
            )
        return self.version(identifier)

    def rename(self, dataset_id: str, request: DatasetRename) -> dict[str, Any]:
        with self.engine.begin() as c:
            renamed = rows(
                c,
                """UPDATE datasets SET name=:name,updated_at=:now
                WHERE id=:id AND deleted_at IS NULL AND NOT EXISTS (
                SELECT 1 FROM datasets WHERE id<>:id AND deleted_at IS NULL
                AND trim(name)=:name) RETURNING id,name,created_at,updated_at""",
                id=dataset_id,
                name=request.name.strip(),
                now=timestamp(),
            )
            if not renamed:
                if not rows(
                    c, "SELECT id FROM datasets WHERE id=:id AND deleted_at IS NULL", id=dataset_id
                ):
                    raise GalleryError("DATASET_NOT_FOUND", "数据集不存在或已删除")
                raise GalleryError("DATASET_NAME_EXISTS", "数据集名称已存在，请重新命名")
            return renamed[0]

    def version(self, dataset_id: str, version: int = 1) -> dict[str, Any]:
        with self.engine.connect() as c:
            return self._version(c, dataset_id, version)

    @staticmethod
    def _version(c: Connection, dataset_id: str, version: int) -> dict[str, Any]:
        result = rows(
            c,
            """SELECT v.*,d.name,d.format_type FROM dataset_versions v
            JOIN datasets d ON d.id=v.dataset_id WHERE d.id=:id AND v.version_no=:version
            AND d.deleted_at IS NULL""",
            id=dataset_id,
            version=version,
        )
        if not result:
            raise GalleryError("DATASET_NOT_FOUND", "数据集不存在或已删除")
        return result[0]

    def list_datasets(self) -> list[dict[str, Any]]:
        with self.engine.connect() as c:
            datasets = rows(
                c,
                f"""SELECT d.id,d.name,d.format_type,d.created_at,v.id AS version_id,
                busy.dataset_id IS NULL AS can_delete,
                v.version_no,v.import_status,v.origin_kind,v.publication_state,v.stage,
                head.id AS head_id,head.snapshot_no AS main_snapshot_no,
                head.message AS main_message,
                (SELECT count(*) FROM dataset_snapshots WHERE dataset_id=d.id) AS snapshot_count,
                (SELECT count(*) FROM dataset_branches WHERE dataset_id=d.id
                  AND archived=0) AS branch_count,
                (SELECT count(*) FROM dataset_releases WHERE dataset_id=d.id) AS release_count,
                v.total_count,v.completed_count,v.error_code,count(i.id) AS sample_count,
                EXISTS (SELECT 1 FROM hand_annotation_tasks ht WHERE ht.version_id=v.id
                  AND ht.status IN ('running','paused')) AS hand_task_active,
                sum(CASE WHEN p.hand_has_predictions=1 OR n.has_hand=1
                  OR ih.id IS NOT NULL THEN 1 ELSE 0 END)
                  AS hand_count,
                count(json_extract(n.summary_json,'$.description')) AS semantic_count,
                sum(CASE WHEN EXISTS (SELECT 1 FROM quality_scans q
                  JOIN cleaning_items ci ON ci.scan_id=q.id
                  JOIN cleaning_batches cb ON cb.id=ci.batch_id
                  WHERE q.stream_id=i.video_stream_id AND q.status='succeeded'
                  AND cb.status='completed' AND ci.status IN ('accepted','rejected'))
                  THEN 1 ELSE 0 END) AS cleaned_count
                FROM datasets d JOIN dataset_versions v ON v.dataset_id=d.id
                LEFT JOIN ({BUSY_DATASETS}) busy ON busy.dataset_id=d.id
                LEFT JOIN dataset_version_items i ON i.dataset_version_id=v.id
                LEFT JOIN dataset_branches main ON main.dataset_id=d.id AND main.name='main'
                LEFT JOIN dataset_snapshots head ON head.id=main.head_id AND head.version_id=v.id
                LEFT JOIN video_preview_bindings p ON p.video_stream_id=i.video_stream_id
                LEFT JOIN egodex_annotations n ON n.video_stream_id=i.video_stream_id
                LEFT JOIN annotation_revisions ih ON ih.video_stream_id=i.video_stream_id
                  AND ih.dataset_id=d.id AND ih.source_clip_id IS NOT NULL
                WHERE d.deleted_at IS NULL GROUP BY d.id,v.id
                ORDER BY d.created_at DESC,d.id,v.version_no""",
            )
            totals = snapshot_counts(c, (r["head_id"] for r in datasets if r["head_id"]))
        for row in datasets:
            counts = totals.get(row.pop("head_id"))
            row["snapshot_hands"] = counts.hand_count if counts else 0
            row["snapshot_semantics"] = counts.semantic_count if counts else 0
            stats = counts.episode_stats if counts else None
            row["episode_stats"] = stats.model_dump() if stats else None
            row["can_delete"] = bool(row["can_delete"])
            row["delete_disabled_reason"] = None if row["can_delete"] else BUSY_REASON
        return datasets

    def version_details(self, dataset_id: str, version_no: int) -> dict[str, Any]:
        """Read version and semantic task identity in one snapshot."""
        with self.engine.connect() as c:
            value = self._version(c, dataset_id, version_no)
            if value["origin_kind"] == "semantic":
                value["semantic_task_id"] = c.execute(
                    text(
                        "SELECT task_id FROM semantic_caption_dataset_tasks "
                        "WHERE output_version_id=:id"
                    ),
                    {"id": value["id"]},
                ).scalar_one()
            return value

    def thumbnail(self, render_id: str) -> Asset:
        identifier = self.thumbnail_asset(render_id)
        with self.engine.connect() as connection:
            return get_asset(connection, identifier)

    @staticmethod
    def _sample(c: Connection, dataset_id: str, version: int, sample_id: str) -> dict[str, Any]:
        found = rows(
            c,
            """SELECT s.id,s.asset_id,s.sample_count,r.image_transform_json,
            act.first_frame,act.stop_frame,act.first_pts_us,
            p.active_hand_normalization_id,p.hand_has_predictions
            FROM dataset_version_items i JOIN dataset_versions v ON v.id=i.dataset_version_id
            JOIN datasets d ON d.id=v.dataset_id JOIN streams s ON s.id=i.video_stream_id
            LEFT JOIN action_samples act ON act.id=i.action_id
            LEFT JOIN video_preview_bindings p ON p.video_stream_id=s.id
            LEFT JOIN video_thumbnail_renders r ON r.id=p.base_thumbnail_id
            WHERE i.id=:sample AND d.id=:dataset AND v.version_no=:version
            AND d.deleted_at IS NULL AND v.publication_state='published' AND s.modality='rgb'""",
            dataset=dataset_id,
            version=version,
            sample=sample_id,
        )
        if not found:
            raise GalleryError("SAMPLE_NOT_FOUND", "样本不存在或版本未发布")
        return found[0]

    def sample_video(self, dataset_id: str, version: int, sample_id: str) -> Asset:
        with self.engine.connect() as c:
            sample = self._sample(c, dataset_id, version, sample_id)
            return get_asset(c, sample["asset_id"])

    def hand_track(
        self,
        dataset_id: str,
        version: int,
        sample_id: str,
        hand_task_id: str | None = None,
        snapshot_id: str | None = None,
    ) -> HandTrack:
        """Use the same precedence as page(): pinned task, active predictions, native hands."""
        with self.engine.connect() as c:
            sample = self._sample(c, dataset_id, version, sample_id)
            normal = (
                sample["active_hand_normalization_id"] if sample["hand_has_predictions"] else None
            )
            inherited = None
            if sample["stop_frame"] is not None and not snapshot_id:
                raise ValueError("动作样本需要指定快照")
            if snapshot_id:
                if hand_task_id:
                    raise ValueError("请指定单一标注来源")
                pinned = rows(
                    c,
                    """SELECT r.normalization_id,r.clip_artifact_id AS artifact_id,k.parameters_json
                    FROM dataset_snapshot_items x JOIN annotation_revisions r ON r.id=x.hand_id
                    JOIN camera_calibrations k ON k.id=x.calibration_id
                    WHERE x.snapshot_id=:sid AND x.item_id=:item AND x.dataset_id=:d""",
                    sid=snapshot_id,
                    item=sample_id,
                    d=dataset_id,
                )
                if not pinned:
                    raise GalleryError("HAND_TRACK_NOT_FOUND", "快照未采用手部标注")
                normal = pinned[0]["normalization_id"]
                if pinned[0]["artifact_id"]:
                    inherited = pinned
            elif not hand_task_id and not normal:
                inherited = rows(
                    c,
                    """SELECT r.normalization_id,r.clip_artifact_id AS artifact_id,k.parameters_json
                    FROM annotation_revisions r JOIN camera_calibrations k ON k.id=r.calibration_id
                    WHERE r.dataset_id=:d AND r.video_stream_id=:stream
                    AND r.source_clip_id IS NOT NULL""",
                    d=dataset_id,
                    stream=sample["id"],
                )
            if hand_task_id:
                normal = c.scalar(
                    text("""SELECT normalization_id FROM hand_annotation_task_inputs
                    WHERE dataset_item_id=:sample AND task_id=:task AND has_predictions=1"""),
                    {"sample": sample_id, "task": hand_task_id},
                )
                if not normal:
                    raise GalleryError("HAND_TRACK_NOT_FOUND", "该任务没有此样本的手部轨迹")
            if inherited:
                found = inherited
                normal = found[0]["normalization_id"]
            elif normal:
                found = rows(
                    c,
                    """SELECT n.artifact_id,k.parameters_json
                    FROM hand_pose_normalizations n
                    JOIN hand_pose_annotations a ON a.id=n.annotation_id
                    JOIN camera_calibrations k ON k.id=a.calibration_id
                    WHERE n.id=:normal AND a.video_stream_id=:stream AND a.status='succeeded'""",
                    normal=normal,
                    stream=sample["id"],
                )
            else:
                found = rows(
                    c,
                    """SELECT n.artifact_id,k.parameters_json
                    FROM egodex_annotations n JOIN camera_calibrations k ON k.id=n.calibration_id
                    WHERE n.video_stream_id=:stream AND n.has_hand=1""",
                    stream=sample["id"],
                )
            if not found:
                raise GalleryError("HAND_TRACK_NOT_FOUND", "该样本没有可用的手部轨迹")
            camera = CameraIntrinsics.model_validate_json(found[0]["parameters_json"])
            transform = json.loads(sample["image_transform_json"] or "{}")
            if (transform.get("source_width"), transform.get("source_height")) != (
                camera.image_width,
                camera.image_height,
            ):
                raise GalleryError("CALIBRATION_RESOLUTION_MISMATCH", "标定分辨率与视频不一致")
            return HandTrack(
                source="egohand" if normal else "egodex",
                video=get_asset(c, sample["asset_id"]),
                artifact=get_asset(c, found[0]["artifact_id"]),
                camera=camera,
                rotation_ccw=transform["rotation_ccw"],
                frame_count=sample["sample_count"],
                first_frame=sample["first_frame"] or 0,
                stop_frame=sample["stop_frame"],
                first_pts_us=sample["first_pts_us"] or 0,
            )

    def delete(self, dataset_id: str) -> None:
        with self.engine.begin() as c:
            acquire_writer(c)
            deliveries = rows(
                c, "SELECT id FROM training_exports WHERE dataset_id=:d", d=dataset_id
            )
            delete_dataset(c, dataset_id)
        for delivery in deliveries:
            try:
                (self.export_root / f"{UUID(delivery['id'])}.zip").unlink(missing_ok=True)
            except (ValueError, OSError):
                # The dataset has already been removed, so a retry cannot undo it.
                logging.getLogger(__name__).warning(
                    "无法清理导出文件 %s", delivery["id"], exc_info=True
                )

    def queue_import(self, dataset_id: str, uri: str) -> dict[str, Any]:
        with self.engine.begin() as c:
            updated = rows(
                c,
                """UPDATE dataset_versions SET import_status='importing',
                publication_state='building',
                stage='checking',directory_uri=:uri,total_count=0,completed_count=0,
                error_code=NULL,error_detail=NULL WHERE
                dataset_id=:id AND version_no=1
                AND origin_kind='import' AND import_status IN
                ('created','failed') AND EXISTS (
                SELECT 1 FROM datasets WHERE id=:id AND
                deleted_at IS NULL) RETURNING *""",
                id=dataset_id,
                uri=uri,
            )
            if not updated:
                raise GalleryError("IMPORT_CONFLICT", "该版本已导入或正在导入")
            return updated[0]

    def progress(self, version_id: str, **values: Any) -> None:
        allowed = {
            "stage",
            "total_count",
            "completed_count",
            "error_code",
            "error_detail",
            "import_status",
        }
        if not values or not set(values) <= allowed:
            raise ValueError("invalid import progress fields")
        if "import_status" in values:
            values["publication_state"] = {
                "created": "draft",
                "importing": "building",
                "succeeded": "published",
                "failed": "failed",
            }[values["import_status"]]
        assignments = ",".join(f"{key}=:{key}" for key in values)
        with self.engine.begin() as c:
            c.execute(
                text(
                    f"UPDATE dataset_versions SET {assignments} "
                    "WHERE id=:id AND import_status='importing'"
                ),
                {**values, "id": version_id},
            )

    def publish(self, version_id: str, members: list[dict[str, Any]]) -> None:
        with self.engine.begin() as c:
            # Take the writer lock before checking the current version.
            c.execute(
                text(
                    "UPDATE dataset_versions SET stage='publishing' "
                    "WHERE id=:id AND import_status='importing'"
                ),
                {"id": version_id},
            )
            state = rows(
                c, "SELECT import_status FROM dataset_versions WHERE id=:id", id=version_id
            )
            if not state or state[0]["import_status"] != "importing":
                raise GalleryError("IMPORT_CONFLICT", "导入状态已变化")
            for position, member in enumerate(members):
                c.execute(
                    text("""INSERT INTO dataset_version_items(id,dataset_version_id,
                    source_revision_id,recording_id,video_stream_id,sample_name,position,created_at)
                    VALUES (:id,:version,:revision,:recording,:stream,:name,:position,:now)"""),
                    {
                        "id": str(uuid4()),
                        "version": version_id,
                        "position": position,
                        "now": timestamp(),
                        **member,
                    },
                )
            c.execute(
                text("""UPDATE dataset_versions SET import_status='succeeded',
                publication_state='published',published_at=:now,stage='completed',
                imported_at=:now,completed_count=total_count WHERE id=:id"""),
                {"id": version_id, "now": timestamp()},
            )
            bootstrap(c, version_id)

    def page(
        self,
        dataset_id: str,
        version: int = 1,
        *,
        annotation: str = "all",
        limit: int = 24,
        cursor: str | None = None,
        hand_task_id: str | None = None,
        completed_only: bool = False,
    ) -> DatasetSamplePage:
        if annotation not in {"all", "hand", "none"} or not 1 <= limit <= 100:
            raise ValueError("invalid sample filter or page size")
        if completed_only and not hand_task_id:
            raise ValueError("仅预览已完成结果时需要指定手部任务")
        cursor_scope = [hand_task_id] if hand_task_id else []
        if completed_only:
            cursor_scope.append("completed")
        after = -1
        if cursor:
            try:
                value = json.loads(base64.urlsafe_b64decode(cursor.encode()).decode())
                if value[:3] != [dataset_id, version, annotation] or type(value[3]) is not int:
                    raise ValueError("cursor scope mismatch")
                if value[4:] != cursor_scope:
                    raise ValueError("cursor task mismatch")
                after = value[3]
                if after < 0:
                    raise ValueError("invalid cursor position")
            except (ValueError, IndexError, TypeError, UnicodeError) as exc:
                raise ValueError("invalid sample cursor") from exc
        with self.engine.connect() as c:
            # Counts, membership and active preview references share one read snapshot.
            found = rows(
                c,
                """SELECT v.id FROM dataset_versions v JOIN datasets d
                ON d.id=v.dataset_id WHERE d.id=:id AND v.version_no=:version
                AND d.deleted_at IS NULL""",
                id=dataset_id,
                version=version,
            )
            if not found:
                raise GalleryError("DATASET_NOT_FOUND", "数据集不存在")
            vid = found[0]["id"]
            if c.scalar(
                text(
                    "SELECT 1 FROM dataset_version_items WHERE dataset_version_id=:id "
                    "AND action_id IS NOT NULL LIMIT 1"
                ),
                dict(id=vid),
            ):
                raise GalleryError("ACTION_SAMPLE", "请从快照浏览动作样本")
            preview_table = "video_preview_bindings"
            preview_join = "p.video_stream_id=i.video_stream_id"
            params: dict[str, Any] = {"id": vid, "task": hand_task_id}
            job_status = """(SELECT status FROM hand_pose_annotations a WHERE
                a.video_stream_id=s.id ORDER BY a.created_at DESC,a.id DESC LIMIT 1)"""
            sample_status = "NULL"
            task_snapshot = None
            if hand_task_id:
                task_snapshot = hand_task_version(c, hand_task_id, vid)["task_snapshot"]
                preview_table = """(SELECT ti.dataset_item_id,ti.status AS task_sample_status,
                    ti.has_predictions AS hand_has_predictions,
                    ti.normalization_id AS active_hand_normalization_id,b.base_thumbnail_id,
                    (SELECT r.id FROM video_thumbnail_renders r
                     WHERE r.hand_normalization_id=ti.normalization_id
                     AND r.video_stream_id=ti.video_stream_id
                     ORDER BY r.created_at DESC,r.id DESC LIMIT 1) AS hand_thumbnail_id,
                    a.status AS hand_job_status FROM hand_annotation_task_inputs ti
                    LEFT JOIN video_preview_bindings b ON b.video_stream_id=ti.video_stream_id
                    LEFT JOIN hand_pose_annotations a ON a.id=ti.annotation_id
                    WHERE ti.task_id=:task)"""
                preview_join = "p.dataset_item_id=i.id"
                job_status, sample_status = "p.hand_job_status", "p.task_sample_status"
            # Task views are pinned to the requested run, including a no-hand result.
            # Filter before both counting and pagination. A successful no-hand
            # prediction is also a result, unlike an unfinished native fallback.
            join_type = "LEFT JOIN"
            if completed_only:
                join_type = "JOIN"
                preview_join += " AND p.task_sample_status='succeeded'"
            join = f"""{join_type} {preview_table} p ON {preview_join}
                LEFT JOIN egodex_annotations n ON n.video_stream_id=i.video_stream_id
                LEFT JOIN annotation_revisions ih ON ih.video_stream_id=i.video_stream_id
                  AND ih.dataset_id=:dataset AND ih.source_clip_id IS NOT NULL AND :task IS NULL"""
            params["dataset"] = dataset_id
            native = "0" if hand_task_id else "coalesce(n.has_hand,0)"
            has_hand = f"(coalesce(p.hand_has_predictions,0)=1 OR {native}=1 OR ih.id IS NOT NULL)"
            counts = rows(
                c,
                f"""SELECT count(*) AS total,coalesce(sum({has_hand}),0) AS hand
                FROM dataset_version_items i {join} WHERE i.dataset_version_id=:id""",
                **params,
            )[0]
            predicate = {"all": "1", "hand": has_hand, "none": f"NOT {has_hand}"}[annotation]
            # The hand layer describes this run (including no predictions). The
            # semantic layer comes from its pinned result or, while pending, input.
            params["snapshot"] = task_snapshot["snapshot_id"] if task_snapshot else None
            data = rows(
                c,
                f"""SELECT i.*,s.asset_id,p.hand_has_predictions,
                p.active_hand_normalization_id,p.base_thumbnail_id,p.hand_thumbnail_id,
                n.id AS native_id,n.summary_json,n.draw_state AS native_draw,
                {native} AS native_hand,
                CASE WHEN {sample_status} IN ('pending','running','error','unknown')
                     AND n.has_hand=1 AND pinned.native_id=n.id AND x.calibration_id IS NOT NULL
                     THEN x.snapshot_id END AS egodex_preview_snapshot_id,
                a.availability AS native_availability,ih.id AS inherited_id,
                ih.native_id AS inherited_native,ia.availability AS inherited_availability,
                CASE WHEN sem.native_id IS NOT NULL THEN 'egodex'
                     WHEN sem.clip_id IS NOT NULL THEN 'clip'
                     WHEN sem.id IS NOT NULL THEN 'manual' ELSE 'none' END AS semantic_source,
                sem.description AS semantic_description,
                {job_status} AS hand_job_status,{sample_status} AS task_sample_status
                FROM dataset_version_items i JOIN streams s ON s.id=i.video_stream_id
                {join} LEFT JOIN assets a ON a.id=n.thumbnail_asset_id
                LEFT JOIN assets ia ON ia.id=ih.clip_thumbnail_id
                LEFT JOIN dataset_snapshot_items x ON x.snapshot_id=:snapshot AND x.item_id=i.id
                LEFT JOIN annotation_revisions pinned ON pinned.id=x.hand_id
                LEFT JOIN annotation_revisions sem ON sem.id=x.semantic_id
                WHERE i.dataset_version_id=:id AND i.position>:after AND {predicate}
                ORDER BY i.position,i.id LIMIT :limit""",
                **params,
                after=after,
                limit=limit + 1,
            )
            more, data = len(data) > limit, data[:limit]
            items = []
            for item in data:
                original = self._thumbnail(c, item["base_thumbnail_id"])
                hand = self._thumbnail(c, item["hand_thumbnail_id"])
                if hand is None and item["active_hand_normalization_id"]:
                    pending = rows(
                        c,
                        """SELECT id FROM video_thumbnail_renders
                        WHERE video_stream_id=:stream AND hand_normalization_id=:normal
                        ORDER BY created_at DESC,id DESC LIMIT 1""",
                        stream=item["video_stream_id"],
                        normal=item["active_hand_normalization_id"],
                    )
                    hand = self._thumbnail(c, pending[0]["id"]) if pending else None
                use_native = bool(item["native_hand"] and not item["hand_has_predictions"])
                inherited = item["inherited_id"] if not item["hand_has_predictions"] else None
                annotated = bool(inherited or use_native or item["hand_has_predictions"])
                # Never count the input snapshot as an EgoHand result. Only use its
                # selected native track for display until this sample finishes.
                preview_snapshot = None if annotated else item["egodex_preview_snapshot_id"]
                if use_native or inherited or preview_snapshot:
                    identifier = inherited or item["native_id"]
                    availability = (
                        item["inherited_availability"] if inherited else item["native_availability"]
                    )
                    ready = availability == "available"
                    draw = (
                        ("drawn" if availability else "no_drawable_hand")
                        if inherited
                        else item["native_draw"]
                    )
                    hand = {
                        "id": identifier,
                        "status": "ready" if ready else "missing",
                        "url": f"/api/thumbnails/{identifier}/image" if ready else None,
                        "filename": f"{item['asset_id']}_{item['video_stream_id']}_hand.jpg",
                        "draw_state": draw,
                    }
                show_hand = annotated or bool(preview_snapshot)
                display = hand if show_hand and hand and hand["status"] == "ready" else original
                reason = None
                if show_hand and hand and hand["draw_state"] == "no_drawable_hand":
                    reason = "FIRST_FRAME_NO_DRAWABLE_HAND"
                    if use_native or inherited or preview_snapshot:
                        hand = None
                elif show_hand and (not hand or hand["status"] != "ready"):
                    reason = "HAND_PREVIEW_" + (hand["status"].upper() if hand else "PENDING")
                items.append(
                    {
                        "sample_id": item["id"],
                        "sample_name": item["sample_name"],
                        "source_revision_id": item["source_revision_id"],
                        "recording_id": item["recording_id"],
                        "video_stream_id": item["video_stream_id"],
                        "source_video_asset_id": item["asset_id"],
                        "has_hand_annotation": annotated,
                        "egodex_preview_snapshot_id": preview_snapshot,
                        "hand_source": "egodex"
                        if use_native or (inherited and item["inherited_native"])
                        else "egohand"
                        if annotated
                        else None,
                        "snapshot_semantic": {
                            "source": item["semantic_source"],
                            "description": item["semantic_description"],
                        }
                        if task_snapshot
                        else None,
                        "egodex": json.loads(item["summary_json"])
                        if item["summary_json"]
                        else None,
                        "hand_job_status": item["hand_job_status"],
                        "task_sample_status": item["task_sample_status"],
                        "active_hand_normalization_id": item["active_hand_normalization_id"],
                        "annotation_note": "NO_HAND_DETECTED"
                        if not annotated and item["active_hand_normalization_id"]
                        else None,
                        "original": original,
                        "hand": None if preview_snapshot else hand,
                        "display_kind": "hand"
                        if display is hand and display
                        else "original"
                        if display
                        else None,
                        "display_url": display["url"] if display else None,
                        "fallback_reason": reason,
                    }
                )
            next_cursor = (
                base64.urlsafe_b64encode(
                    json.dumps(
                        [dataset_id, version, annotation, data[-1]["position"]] + cursor_scope
                    ).encode()
                ).decode()
                if more
                else None
            )
            return DatasetSamplePage.model_validate(
                {
                    "dataset_id": dataset_id,
                    "dataset_version": version,
                    "task_snapshot": task_snapshot,
                    "filter": annotation,
                    "counts": {
                        "all": counts["total"],
                        "hand": counts["hand"],
                        "none": counts["total"] - counts["hand"],
                    },
                    "items": items,
                    "next_cursor": next_cursor,
                }
            )

    @staticmethod
    def _thumbnail(c: Connection, identifier: str | None) -> dict[str, Any] | None:
        if not identifier:
            return None
        result = rows(
            c,
            """SELECT r.*,a.availability FROM video_thumbnail_renders r
            LEFT JOIN assets a ON a.id=r.thumbnail_asset_id WHERE r.id=:id""",
            id=identifier,
        )
        if not result:
            return None
        item = result[0]
        state = (
            "missing"
            if item["status"] == "ready" and item["availability"] != "available"
            else item["status"]
        )
        return {
            "id": item["id"],
            "status": state,
            "filename": item["filename"],
            "url": f"/api/thumbnails/{item['id']}/image" if state == "ready" else None,
            "draw_state": item["draw_state"],
            "error_code": item["error_code"],
        }

    def thumbnail_asset(self, identifier: str) -> str:
        UUID(identifier)
        with self.engine.connect() as c:
            result = rows(
                c,
                """WITH previews AS (
                SELECT a.id,r.video_stream_id FROM video_thumbnail_renders r JOIN assets a
                ON a.id=r.thumbnail_asset_id WHERE r.id=:id AND r.status='ready'
                AND a.managed=1 AND a.media_type='image/jpeg'
                UNION ALL SELECT a.id,h.video_stream_id FROM annotation_revisions h JOIN assets a
                ON a.id=h.clip_thumbnail_id WHERE h.id=:id AND h.source_clip_id IS NOT NULL
                AND a.managed=1 AND a.media_type='image/jpeg'
                UNION ALL SELECT a.id,n.video_stream_id FROM egodex_annotations n JOIN assets a
                ON a.id=n.thumbnail_asset_id WHERE n.id=:id AND n.draw_state='drawn'
                AND a.managed=1 AND a.media_type='image/jpeg')
                SELECT p.id FROM previews p WHERE EXISTS (
                  SELECT 1 FROM dataset_version_items i
                  JOIN dataset_versions v ON v.id=i.dataset_version_id
                  JOIN datasets d ON d.id=v.dataset_id
                  WHERE i.video_stream_id=p.video_stream_id AND d.deleted_at IS NULL)""",
                id=identifier,
            )
            if not result:
                raise GalleryError("THUMBNAIL_NOT_FOUND", "缩略图暂不可用")
            return str(result[0]["id"])
