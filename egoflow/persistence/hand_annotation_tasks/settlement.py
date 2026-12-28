"""HandAnnotationTaskRepository settlement operations; transaction boundaries are owned here."""

from sqlalchemy import Engine, text

from egoflow.core.task_lifecycle import TaskState, decide_settlement, parse_control_action
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskError,
)
from egoflow.datasets.task_policies import HAND_CONTROLS
from egoflow.persistence.common import acquire_writer, rows, timestamp
from egoflow.persistence.hand_annotation_tasks import ownership
from egoflow.persistence.versioning import tasks as history_tasks


def request_action(engine: Engine, task_id: str, action: str) -> None:
    if action not in ("pause", "terminate"):
        raise ValueError("invalid hand task action")
    with engine.begin() as c:
        acquire_writer(c)
        found = rows(c, "SELECT * FROM hand_annotation_tasks WHERE id=:id", id=task_id)
        if not found:
            raise HandAnnotationTaskError("HAND_CONTROL_INVALID", "当前状态不支持此操作")
        task = found[0]
        # Retired tasks cannot be resumed. Allow users to release a paused
        # task's dataset without dispatching another inference run.
        if (
            task["status"] == "paused"
            and action == "terminate"
            and not ownership.has_local_model(task["config_json"])
        ):
            c.execute(
                text("""UPDATE hand_annotation_tasks SET status='terminated',phase='finished',
                finished_at=:now,updated_at=:now WHERE id=:id"""),
                dict(id=task_id, now=timestamp()),
            )
            return
        state = TaskState(task["status"], task["phase"], task["requested_action"])
        if HAND_CONTROLS.decide(state, parse_control_action(action)) == "reject":
            raise HandAnnotationTaskError("HAND_CONTROL_INVALID", "当前状态不支持此操作")
        result = c.execute(
            text("""UPDATE hand_annotation_tasks SET requested_action=:action,
            phase=:phase,updated_at=:now WHERE id=:id AND status='running'
            AND requested_action IS NULL AND phase<>'publishing'"""),
            dict(
                id=task_id,
                action=action,
                phase="pausing" if action == "pause" else "stopping",
                now=timestamp(),
            ),
        )
        if result.rowcount != 1:
            raise HandAnnotationTaskError("HAND_CONTROL_INVALID", "当前状态不支持此操作")


def settle(
    engine: Engine, task_id: str, token: str, *, code: str | None = None, detail: str | None = None
) -> None:
    with engine.begin() as c:
        t = ownership.fenced(engine, c, task_id, token)
        remaining = rows(
            c,
            "SELECT count(*) AS n FROM hand_annotation_task_inputs "
            "WHERE task_id=:id AND status<>'succeeded'",
            id=task_id,
        )[0]["n"]
        status = decide_settlement(
            requested_action=t["requested_action"],
            has_remaining_work=bool(remaining),
            error_code=code,
        )
        reason = code or ("USER_PAUSED" if status == "paused" else None)
        now = timestamp()
        c.execute(
            text("""UPDATE hand_annotation_tasks SET status=:status,phase=:phase,
            pause_reason=:reason,last_error_code=:code,error_detail=:detail,
            finished_at=:finished,updated_at=:now,requested_action=NULL WHERE id=:id"""),
            dict(
                status=status,
                phase="finished" if status in ("completed", "terminated") else "idle",
                reason=reason,
                code=code,
                detail=detail,
                finished=now if status in ("completed", "terminated") else None,
                now=now,
                id=task_id,
            ),
        )
        c.execute(
            text("""UPDATE hand_annotation_task_runs SET status=:status,
            finished_at=:now,error_code=:code,error_detail=:detail WHERE id=:id"""),
            dict(status=status, now=now, code=code, detail=detail, id=t["active_run_id"]),
        )
        if status == "completed":
            history_tasks.complete(c, task_id, output="hand")
