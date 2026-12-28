"""HandAnnotationTaskRepository queries operations; transaction boundaries are owned here."""

from typing import Any, cast

from sqlalchemy import Connection, Engine

from egoflow.core.task_lifecycle import TaskState
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskError,
)
from egoflow.datasets.task_policies import HAND_CONTROLS
from egoflow.datasets.task_views import HandTaskResult, TaskPage, VersionOption
from egoflow.persistence.common import rows
from egoflow.persistence.hand_annotation_tasks import ownership
from egoflow.persistence.task_rows import HandExecution
from egoflow.persistence.versioning.history import add_targets, hand_task_version


def options(engine: Engine) -> list[VersionOption]:
    with engine.connect() as c:
        values = rows(
            c,
            """SELECT v.id,d.id AS dataset_id,d.name,v.version_no,
            v.publication_state,count(i.id) AS sample_count,count(i.action_id) AS actions
            FROM dataset_versions v
            JOIN datasets d ON d.id=v.dataset_id LEFT JOIN dataset_version_items i
            ON i.dataset_version_id=v.id WHERE d.deleted_at IS NULL
            GROUP BY v.id ORDER BY d.created_at DESC,v.version_no DESC""",
        )
        add_targets(c, values)
    for value in values:
        reason = (
            "版本尚未发布"
            if value["publication_state"] != "published"
            else ("空数据不支持标注" if not value["sample_count"] else None)
        )
        if value.pop("actions"):
            reason = "动作样本请回到来源 Episode 快照进行标注"
        elif reason is None and not value["targets"]:
            reason = "没有独立快照，请选择任务的输入快照"
        value.update(selectable=reason is None, disabled_reason=reason)
    return cast(list[VersionOption], values)


def snapshot(
    engine: Engine, version_id: str, snapshot_id: str | None = None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    with engine.connect() as c:
        versions = rows(
            c,
            """SELECT v.*,d.name FROM dataset_versions v
            JOIN datasets d ON d.id=v.dataset_id WHERE v.id=:id
            AND d.deleted_at IS NULL AND v.publication_state='published'""",
            id=version_id,
        )
        members = rows(
            c,
            """SELECT i.*,s.asset_id AS video_asset_id,a.sha256 AS video_sha256,
            (SELECT b.calibration_id FROM video_calibration_bindings b
             WHERE b.video_stream_id=i.video_stream_id AND NOT EXISTS (
               SELECT 1 FROM video_calibration_bindings n WHERE n.supersedes_id=b.id))
            AS calibration_id FROM dataset_version_items i JOIN streams s
            ON s.id=i.video_stream_id JOIN assets a ON a.id=s.asset_id
            WHERE i.dataset_version_id=:id AND s.modality='rgb' ORDER BY i.position""",
            id=version_id,
        )
        if snapshot_id:
            pinned = {
                row["item_id"]: row["calibration_id"]
                for row in rows(
                    c,
                    "SELECT item_id,calibration_id FROM dataset_snapshot_items "
                    "WHERE snapshot_id=:sid",
                    sid=snapshot_id,
                )
            }
            for member in members:
                member["calibration_id"] = pinned.get(member["id"])
    if not versions or not members:
        raise HandAnnotationTaskError("HAND_INPUT_INVALID", "请选择已发布的非空数据集版本")
    return versions[0], members


def view(engine: Engine, task_id: str) -> HandTaskResult:
    with engine.connect() as c:
        return _view(c, task_id)


def _view(c: Connection, task_id: str) -> HandTaskResult:
    t = ownership._task(c, task_id)
    counts = {s: 0 for s in ("pending", "running", "succeeded", "error", "unknown")}
    for value in rows(
        c,
        "SELECT status,count(*) AS n FROM hand_annotation_task_inputs "
        "WHERE task_id=:id GROUP BY status",
        id=task_id,
    ):
        counts[value["status"]] = value["n"]
    t.update(hand_task_version(c, task_id, t["version_id"]))
    t["reused_count"] = rows(
        c,
        "SELECT count(*) AS n FROM hand_annotation_task_inputs WHERE task_id=:id AND reused=1",
        id=task_id,
    )[0]["n"]
    local = ownership.has_local_model(t.pop("config_json"))
    t["backend"] = "local_grpc" if local else "legacy"
    t.pop("config_sha256")
    t.pop("idempotency_key")
    t.pop("request_sha256")
    t.update({key + "_count": value for key, value in counts.items()})
    t["progress_completed_count"] = counts["succeeded"]
    actions = HAND_CONTROLS.available_actions(
        TaskState(t["status"], t["phase"], t["requested_action"])
    )
    if not local and t["status"] == "paused":
        actions = ["details", "terminate"]
    t["available_actions"] = actions
    return cast(HandTaskResult, t)


def page(engine: Engine, page: int = 1, page_size: int = 10) -> TaskPage[HandTaskResult]:
    if page < 1 or page_size not in (10, 20, 50):
        raise ValueError("invalid hand task page")
    with engine.connect() as c:
        total = rows(c, "SELECT count(*) AS n FROM hand_annotation_tasks")[0]["n"]
        ids = rows(
            c,
            "SELECT id FROM hand_annotation_tasks ORDER BY task_no DESC "
            "LIMIT :limit OFFSET :offset",
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return dict(
            tasks=[_view(c, t["id"]) for t in ids], total=total, page=page, page_size=page_size
        )


def active(engine: Engine) -> HandExecution | None:
    with engine.connect() as c:
        values = rows(c, "SELECT * FROM hand_annotation_tasks WHERE status='running'")
    return cast(HandExecution, values[0]) if values else None
