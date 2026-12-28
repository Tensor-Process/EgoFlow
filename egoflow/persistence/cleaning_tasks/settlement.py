"""CleaningTaskRepository settlement operations; transaction boundaries are owned here."""

from uuid import uuid4

from sqlalchemy import Engine, text

from egoflow.core.task_lifecycle import TaskState, parse_control_action
from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskError,
)
from egoflow.datasets.task_policies import CLEANING_CONTROLS
from egoflow.persistence.cleaning_tasks import ownership
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.versioning import tasks as history_tasks


def request_action(engine: Engine, task: str, action: str) -> None:
    if action not in ("pause", "terminate"):
        raise ValueError("unknown cleaning action")
    with engine.begin() as c:
        ownership.writer(c)
        task_row = ownership._task(c, task)
        state = TaskState(task_row["status"], task_row["phase"], task_row["requested_action"])
        if CLEANING_CONTROLS.decide(state, parse_control_action(action)) == "reject":
            if state.status == "running" and state.phase not in CLEANING_CONTROLS.blocked_phases:
                raise CleaningTaskError("TASK_CONFLICT", "任务正在处理另一个控制请求")
            raise CleaningTaskError("TASK_CONFLICT", "当前任务状态不支持此操作")
        c.execute(
            text("""UPDATE cleaning_tasks SET
requested_action=:action,phase=:phase,updated_at=:now
            WHERE id=:id"""),
            dict(
                id=task,
                action=action,
                phase="pausing" if action == "pause" else "stopping",
                now=timestamp(),
            ),
        )


def stop(
    engine: Engine, task: str, token: str, *, reason: str | None = None, detail: str | None = None
) -> None:
    """Called with launch coordination held, AFTER releasing the execution lock."""
    now = timestamp()
    with engine.begin() as c:
        ownership.writer(c)
        t = ownership.fenced(c, task, token)
        status = "terminated" if t["requested_action"] == "terminate" else "paused"
        code = reason or ("USER_TERMINATED" if status == "terminated" else "USER_PAUSED")
        # A crashed worker may have left one claimed item/scan. The caller
        # proved exclusive ownership before stopping, so these are no longer
        # executing; expose them as pending rather than a phantom running item.
        c.execute(
            text("""UPDATE quality_scans SET status='failed',
            error_code='WORKER_INTERRUPTED',error_message='cleaning worker stopped',
            finished_at=:now WHERE status='running' AND id IN (
            SELECT scan_id FROM cleaning_items WHERE batch_id=:batch AND status='running')"""),
            dict(now=now, batch=t["batch_id"]),
        )
        c.execute(
            text("""UPDATE cleaning_items SET status='pending' WHERE batch_id=:batch
            AND status='running'"""),
            dict(batch=t["batch_id"]),
        )
        c.execute(
            text("""UPDATE cleaning_task_runs SET
status=:status,finished_at=:now,error_code=:code,error_detail=:detail
            WHERE id=:id"""),
            dict(
                id=t["active_run_id"],
                status=(
                    "interrupted"
                    if reason in ("WORKER_INTERRUPTED", "SERVER_RESTARTED")
                    else "start_failed"
                    if reason == "WORKER_START_FAILED"
                    else status
                ),
                now=now,
                code=reason,
                detail=detail,
            ),
        )
        c.execute(
            text(
                "UPDATE cleaning_batches SET status='interrupted' WHERE id=:id AND "
                "status<>'completed' "
            ),
            dict(id=t["batch_id"]),
        )
        if status == "terminated":
            c.execute(
                text(
                    "UPDATE dataset_versions SET "
                    "publication_state='aborted',stage='aborted' WHERE id=:id"
                ),
                dict(id=t["output_version_id"]),
            )
        c.execute(
            text("""UPDATE cleaning_tasks SET status=:status,phase=:phase,requested_action=NULL,
            updated_at=:now,last_paused_at=:paused,finished_at=:finished,pause_reason=:pause,
            termination_reason=:termination,last_error_code=:error WHERE id=:id"""),
            dict(
                id=task,
                status=status,
                phase="finished" if status == "terminated" else "idle",
                now=now,
                paused=now if status == "paused" else t["last_paused_at"],
                finished=now if status == "terminated" else None,
                pause=code if status == "paused" else None,
                termination=code if status == "terminated" else None,
                error=reason,
            ),
        )


def publish(engine: Engine, task: str, token: str) -> bool:
    """Transition, exact accepted membership, batch seal and task completion are atomic."""
    now = timestamp()
    with engine.begin() as c:
        ownership.writer(c)
        t = ownership.fenced(c, task, token)
        if t["requested_action"]:
            return False
        if rows(
            c,
            "SELECT id FROM cleaning_items WHERE batch_id=:batch AND status NOT IN "
            "('accepted','rejected') LIMIT 1",
            batch=t["batch_id"],
        ):
            return False
        c.execute(
            text("UPDATE cleaning_tasks SET phase='publishing',updated_at=:now WHERE id=:id"),
            dict(id=task, now=now),
        )
        accepted = rows(
            c,
            """SELECT ti.* FROM cleaning_task_inputs ti JOIN cleaning_items ci
            ON ci.id=ti.cleaning_item_id WHERE ti.task_id=:id AND ci.status='accepted'
            ORDER BY ti.position""",
            id=task,
        )
        for position, m in enumerate(accepted):
            c.execute(
                text("""INSERT INTO
dataset_version_items(id,dataset_version_id,source_revision_id,
                recording_id,video_stream_id,sample_name,position,created_at,
                origin_item_id,cleaning_item_id)
                VALUES(:id,:version,:source,:recording,:stream,:name,
                :position,:now,:origin,:item)"""),
                dict(
                    id=str(uuid4()),
                    version=t["output_version_id"],
                    source=m["source_revision_id"],
                    recording=m["recording_id"],
                    stream=m["video_stream_id"],
                    name=m["sample_name"],
                    position=position,
                    now=now,
                    origin=m["input_dataset_item_id"],
                    item=m["cleaning_item_id"],
                ),
            )
        c.execute(
            text(
                "UPDATE dataset_versions SET "
                "publication_state='published',published_at=:now,total_count=:n,"
                "completed_count=:n,stage='completed' WHERE id=:id"
            ),
            dict(id=t["output_version_id"], now=now, n=len(accepted)),
        )
        c.execute(
            text("UPDATE cleaning_batches SET status='completed',finished_at=:now WHERE id=:id"),
            dict(id=t["batch_id"], now=now),
        )
        c.execute(
            text("UPDATE cleaning_task_runs SET status='completed',finished_at=:now WHERE id=:id"),
            dict(id=t["active_run_id"], now=now),
        )
        c.execute(
            text(
                "UPDATE cleaning_tasks SET "
                "status='completed',phase='finished',finished_at=:now,updated_at=:now "
                "WHERE id=:id"
            ),
            dict(id=task, now=now),
        )
        history_tasks.complete(c, task, output="cleaning", version=t["output_version_id"])
    return True
