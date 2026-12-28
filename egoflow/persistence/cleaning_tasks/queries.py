"""CleaningTaskRepository queries operations; transaction boundaries are owned here."""

from typing import cast

from sqlalchemy import Connection, Engine

from egoflow.core.task_lifecycle import TaskState
from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskError,
    CleaningTaskView,
)
from egoflow.datasets.task_policies import CLEANING_CONTROLS
from egoflow.datasets.task_views import CleaningTaskResult, CleaningVersionOption, TaskPage
from egoflow.persistence.cleaning_tasks import ownership
from egoflow.persistence.common import rows
from egoflow.persistence.task_rows import CleaningExecution, CleaningFailure
from egoflow.persistence.versioning.history import add_targets, task_history


def options(engine: Engine, input_id: str | None = None) -> list[CleaningVersionOption]:
    with engine.connect() as c:
        versions = rows(
            c,
            """SELECT v.id,v.dataset_id,d.name,v.version_no,v.publication_state,
            (SELECT count(*) FROM dataset_version_items i WHERE i.dataset_version_id=v.id)
            AS sample_count,
            EXISTS (SELECT 1 FROM dataset_version_items i WHERE i.dataset_version_id=v.id
                AND i.action_id IS NOT NULL) AS actions,
            EXISTS (SELECT 1 FROM cleaning_tasks t WHERE t.output_version_id=v.id) AS
            reserved
            FROM dataset_versions v JOIN datasets d ON d.id=v.dataset_id
            WHERE d.deleted_at IS NULL ORDER BY d.created_at DESC,v.version_no""",
        )
        if not input_id:
            add_targets(c, versions)
    source = next((v for v in versions if v["id"] == input_id), None)
    if input_id and source is None:
        raise CleaningTaskError("INPUT_NOT_FOUND", "清洗前版本不存在")
    result = []
    for v in versions:
        if input_id and source and v["dataset_id"] != source["dataset_id"]:
            continue
        reason = None
        actions = v.pop("actions")
        if input_id:
            if v["id"] == input_id:
                reason = "不能选择清洗前版本"
            elif v["reserved"]:
                reason = "此版本已被清洗任务占用"
            elif v["publication_state"] != "draft" or v["sample_count"]:
                reason = "仅支持未发布的空白版本"
        elif v["publication_state"] != "published":
            reason = "版本尚未发布"
        elif not v["sample_count"]:
            reason = "空数据不支持清洗"
        elif actions:
            reason = "动作样本请回到来源 Episode 快照进行清洗"
        elif not v["targets"]:
            reason = "没有独立快照，请选择任务的输入快照"
        # Empty drafts also show the requested empty-state explanation.
        if not input_id and not v["sample_count"] and v["publication_state"] == "draft":
            reason = "空数据不支持清洗"
        result.append({**v, "selectable": reason is None, "disabled_reason": reason})
    return cast(list[CleaningVersionOption], result)


def active(engine: Engine) -> CleaningExecution | None:
    with engine.connect() as c:
        found = rows(c, "SELECT * FROM cleaning_tasks WHERE status='running'")
    return cast(CleaningExecution, found[0]) if found else None


def item_failure(engine: Engine, item_id: str) -> CleaningFailure | None:
    with engine.connect() as c:
        found = rows(
            c,
            "SELECT error_message FROM cleaning_items WHERE id=:id AND status='error'",
            id=item_id,
        )
    return cast(CleaningFailure, found[0]) if found else None


def view(engine: Engine, task: str) -> CleaningTaskResult:
    with engine.connect() as c:
        return _view(c, task)


def _view(c: Connection, task: str) -> CleaningTaskResult:
    t = ownership._task(c, task)
    counts = {s: 0 for s in ("accepted", "rejected", "error", "pending", "running")}
    for r in rows(
        c,
        "SELECT status,count(*) AS n FROM cleaning_items WHERE batch_id=:id GROUP BY status",
        id=t["batch_id"],
    ):
        counts[r["status"]] = r["n"]
    versions = rows(
        c,
        """SELECT i.dataset_id,i.version_no AS input_version_no,
                  o.version_no AS output_version_no
           FROM dataset_versions i JOIN dataset_versions o ON o.id=:output
           WHERE i.id=:input""",
        input=t["input_version_id"],
        output=t["output_version_id"],
    )[0]
    actions = CLEANING_CONTROLS.available_actions(
        TaskState(t["status"], t["phase"], t["requested_action"])
    )
    value = {key: t[key] for key in CleaningTaskView.model_fields if key in t}
    value.update(versions)
    value["history"] = task_history(c, task, versions["dataset_id"])
    value.update({s + "_count": n for s, n in counts.items()})
    value.update(
        progress_completed_count=counts["accepted"] + counts["rejected"],
        available_actions=actions,
    )
    return cast(CleaningTaskResult, CleaningTaskView.model_validate(value).model_dump(mode="json"))


def page(engine: Engine, page: int = 1, page_size: int = 10) -> TaskPage[CleaningTaskResult]:
    if page < 1 or page_size not in (10, 20, 50):
        raise ValueError("invalid cleaning task page")
    with engine.connect() as c:
        total = rows(c, "SELECT count(*) AS n FROM cleaning_tasks")[0]["n"]
        ids = rows(
            c,
            "SELECT id FROM cleaning_tasks ORDER BY task_no DESC LIMIT :limit OFFSET :offset",
            limit=page_size,
            offset=(page - 1) * page_size,
        )
        return dict(
            tasks=[_view(c, t["id"]) for t in ids], total=total, page=page, page_size=page_size
        )
