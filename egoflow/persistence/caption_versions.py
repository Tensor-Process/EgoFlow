"""Transactional dataset lineage and clip projections for managed caption tasks."""

import json
from typing import Any, cast
from uuid import uuid4

from sqlalchemy import Connection, text

from egoflow.core.errors import JobError
from egoflow.core.task_lifecycle import TaskState
from egoflow.datasets.task_policies import CAPTION_CONTROLS
from egoflow.datasets.task_views import CaptionClip, ItemPage
from egoflow.datasets.versioning.contracts import BranchCreate, Target
from egoflow.persistence.annotation_assets import get_asset
from egoflow.persistence.annotations.storage import resolve_scope, scope_id
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.versioning import tasks as history_tasks
from egoflow.persistence.versioning.history import task_history


def version_inputs(c: Connection, identifier: str) -> list[dict[str, Any]]:
    version = rows(
        c,
        """SELECT v.id FROM dataset_versions v JOIN datasets d ON d.id=v.dataset_id
      WHERE v.id=:id AND v.publication_state='published' AND d.deleted_at IS NULL""",
        id=identifier,
    )
    if not version:
        raise JobError("INPUT_UNAVAILABLE", "请选择已发布的非空数据集版本")
    members = rows(
        c,
        """SELECT i.*,r.duration_us,s.asset_id FROM dataset_version_items i
      JOIN recordings r ON r.id=i.recording_id JOIN streams s ON s.id=i.video_stream_id
      WHERE i.dataset_version_id=:id ORDER BY i.position,i.id""",
        id=identifier,
    )
    if not members:
        raise JobError("EMPTY_INPUT", "空数据集不能进行语义标注")
    for member in members:
        if member.pop("action_id", None):
            raise JobError("ACTION_SAMPLE", "语义标注请从来源 Episode 快照启动")
        member["input_item_id"] = member["id"]
        member["video_asset"] = get_asset(c, member["asset_id"]).model_dump(mode="json")
    return members


def reserve(c: Connection, task: str, definition: dict[str, Any]) -> None:
    identifier = definition.get("input_version_id")
    if not identifier:
        return
    target: Target | BranchCreate | None = None
    if data := definition.get("target"):
        target = (
            BranchCreate.model_validate(data) if "name" in data else Target.model_validate(data)
        )
    history_tasks.bind(c, task, "semantic", identifier, target)
    members = version_inputs(c, identifier)
    source = rows(
        c,
        """SELECT v.*,d.name FROM dataset_versions v JOIN datasets d ON d.id=v.dataset_id
      WHERE v.id=:id""",
        id=identifier,
    )[0]
    if definition.get("result_mode") == "annotations":
        c.execute(
            text("""INSERT INTO semantic_caption_dataset_tasks
          (task_id,task_no,input_version_id,input_label,result_mode)
          VALUES(:task,(SELECT rowid FROM semantic_caption_tasks WHERE id=:task),
                 :version,:label,'annotations')"""),
            dict(
                task=task, version=identifier, label=f"{source['name']} / V{source['version_no']}"
            ),
        )
        for member in members:
            scope = resolve_scope(c, member["id"])
            c.execute(
                text("""INSERT INTO semantic_caption_samples(task_id,input_item_id,scope_id)
                VALUES (:task,:item,:scope)"""),
                dict(task=task, item=member["id"], scope=scope_id(c, source["dataset_id"], scope)),
            )
        return
    number: int = c.execute(
        text("SELECT max(version_no)+1 FROM dataset_versions WHERE dataset_id=:id"),
        {"id": source["dataset_id"]},
    ).scalar_one()
    output = str(uuid4())
    c.execute(
        text("""INSERT INTO dataset_versions(id,dataset_id,version_no,created_at,origin_kind,
      publication_state,source_version_id,stage) VALUES(:id,:dataset,:number,:now,
      'semantic','building',:source,'captioning')"""),
        dict(
            id=output,
            dataset=source["dataset_id"],
            number=number,
            now=timestamp(),
            source=identifier,
        ),
    )
    c.execute(
        text("""INSERT INTO semantic_caption_dataset_tasks
      (task_id,task_no,input_version_id,output_version_id,input_label,output_label)
      VALUES(:task,(SELECT rowid FROM semantic_caption_tasks WHERE id=:task),:source,:output,
      :before,:after)"""),
        dict(
            task=task,
            source=identifier,
            output=output,
            before=f"{source['name']} / V{source['version_no']}",
            after=f"{source['name']} / V{number}",
        ),
    )
    for member in members:
        c.execute(
            text("INSERT INTO semantic_caption_samples(task_id,input_item_id) VALUES(:task,:item)"),
            dict(task=task, item=member["id"]),
        )


def decorate(c: Connection, task: dict[str, Any]) -> None:
    found = rows(
        c,
        """SELECT dt.*,i.dataset_id,i.version_no AS input_version_no,
      o.version_no AS output_version_no,o.stage AS phase,o.publication_state
      FROM semantic_caption_dataset_tasks dt JOIN dataset_versions i ON i.id=dt.input_version_id
      LEFT JOIN dataset_versions o ON o.id=dt.output_version_id WHERE dt.task_id=:task""",
        task=task["id"],
    )
    task["language"] = task["definition"].get("language", "en")
    if found:
        link = found[0]
        annotations = link["result_mode"] == "annotations"
        if annotations:
            task.update({k: v for k, v in link.items() if v is not None})
            task["output_label"] = "语义标注"
            task["result_kind"] = "annotations"
            task.update(
                rows(
                    c,
                    """SELECT coalesce(sum(z.segment_count),0) AS candidate_segment_count,
                coalesce(sum(z.needs_review_count),0) AS needs_review_count,
                coalesce(sum(CASE WHEN r.segment_decision<>'keep'
                     THEN coalesce(z.gap_count,1) ELSE 0 END),0) AS gap_count,
                count(CASE WHEN r.segment_decision<>'keep' AND coalesce(z.gap_count,1)>0
                     THEN 1 END) AS incomplete_sample_count,
                count(CASE WHEN r.segment_decision='skip' OR r.overview_decision='skip'
                     THEN 1 END) AS skipped_layer_sample_count
                FROM semantic_sample_results r
                LEFT JOIN segment_set_revisions z ON z.id=r.candidate_set_id
                WHERE r.task_id=:task""",
                    task=task["id"],
                )[0]
            )
        else:
            task.update(link)
        task["history"] = task_history(c, task["id"], task["dataset_id"])
        task["submitted_count"] = c.execute(
            text("SELECT count(*) FROM semantic_caption_samples WHERE task_id=:task"),
            {"task": task["id"]},
        ).scalar_one()
        task["progress_completed_count"] = c.execute(
            text(
                "SELECT count(*) FROM semantic_caption_samples WHERE task_id=:task AND "
                "status='completed'"
            ),
            {"task": task["id"]},
        ).scalar_one()
        # Legacy progress is window-based even while media export is pending.
        if annotations:
            task["progress"] = task["progress_completed_count"] / task["submitted_count"]
        task["clip_count"] = c.execute(
            text("SELECT count(*) FROM semantic_caption_clips WHERE task_id=:task"),
            {"task": task["id"]},
        ).scalar_one()
    else:
        task.update(
            task_no=0,
            input_label="旧批次任务",
            output_label="时间段候选",
            submitted_count=task["total"],
            progress_completed_count=task["counts"]["succeeded"],
            clip_count=0,
        )
    task["available_actions"] = CAPTION_CONTROLS.available_actions(
        TaskState(task["status"], task.get("phase"), task["requested_action"])
    )


def settle_version(c: Connection, task: str, status: str, error: str | None) -> None:
    found = rows(
        c,
        "SELECT result_mode,output_version_id FROM semantic_caption_dataset_tasks "
        "WHERE task_id=:task",
        task=task,
    )
    if not found:
        return
    if found[0]["result_mode"] == "annotations":
        if status == "completed":
            history_tasks.complete(c, task, output="annotations")
        return
    count: int = c.execute(
        text("SELECT count(*) FROM semantic_caption_clips WHERE task_id=:task"), {"task": task}
    ).scalar_one()
    c.execute(
        text("""UPDATE dataset_versions SET publication_state=:state,published_at=:published,
      stage=:stage,total_count=:count,completed_count=:count,error_code=:error WHERE id=:id"""),
        dict(
            id=found[0]["output_version_id"],
            state={"completed": "published", "terminated": "aborted"}.get(status, "building"),
            published=timestamp() if status == "completed" else None,
            stage=status,
            count=count,
            error=error,
        ),
    )

    if status == "completed":
        history_tasks.complete(
            c, task, output="legacy_clips", version=found[0]["output_version_id"]
        )


def clip_page(c: Connection, task: str, page: int, page_size: int) -> ItemPage[CaptionClip]:
    if page < 1 or not 1 <= page_size <= 50:
        raise ValueError("invalid clip pagination")
    total: int = c.execute(
        text("SELECT count(*) FROM semantic_caption_clips WHERE task_id=:task"), {"task": task}
    ).scalar_one()
    items = rows(
        c,
        """SELECT clip.*,dt.output_version_id FROM semantic_caption_clips clip
      JOIN semantic_caption_dataset_tasks dt ON dt.task_id=clip.task_id
      WHERE clip.task_id=:task ORDER BY clip.sample_name COLLATE BINARY,clip.id LIMIT
      :limit OFFSET :offset""",
        task=task,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    for item in items:
        item["video_url"] = f"/api/semantic-caption-tasks/{task}/clips/{item['id']}/video"
        item["thumbnail_url"] = f"/api/semantic-caption-tasks/{task}/clips/{item['id']}/thumbnail"
        item["duration_us"] = item["end_us"] - item["start_us"]
        item["needs_review"] = bool(item["needs_review"])
        item["provenance"] = json.loads(item.pop("provenance_json"))
    return dict(items=cast(list[CaptionClip], items), total=total, page=page, page_size=page_size)
