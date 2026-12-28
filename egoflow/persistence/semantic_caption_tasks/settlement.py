"""SemanticCaptionTaskRepository settlement operations; transaction boundaries are owned here."""

from sqlalchemy import Engine, text

from egoflow.core.errors import JobError
from egoflow.core.task_lifecycle import TaskState, decide_settlement, parse_control_action
from egoflow.datasets.task_policies import CAPTION_CONTROLS
from egoflow.persistence import caption_versions
from egoflow.persistence.common import acquire_writer, timestamp


def request_action(engine: Engine, identifier: str, action: str) -> None:
    if action not in ("pause", "terminate"):
        raise ValueError("invalid action")
    with engine.begin() as c:
        acquire_writer(c)
        row = (
            c.execute(text("SELECT * FROM semantic_caption_tasks WHERE id=:id"), {"id": identifier})
            .mappings()
            .first()
        )
        if row is None:
            raise JobError("JOB_NOT_FOUND", "caption task not found")
        decision = CAPTION_CONTROLS.decide(
            TaskState(row["status"], None, row["requested_action"]), parse_control_action(action)
        )
        if decision == "reject":
            raise JobError("TASK_STATE_INVALID", "task is not controllable")
        if decision == "unchanged":
            return
        if row["status"] == "paused" and action == "terminate":
            terminated = (
                c.execute(
                    text("""UPDATE semantic_caption_tasks SET status='terminated',
                requested_action=NULL,finished_at=:now WHERE id=:id AND status='paused'
                RETURNING error_code"""),
                    dict(id=identifier, now=timestamp()),
                )
                .mappings()
                .first()
            )
            if terminated is None:
                raise JobError("TASK_STATE_INVALID", "task is not controllable")
            caption_versions.settle_version(c, identifier, "terminated", terminated["error_code"])
        elif row["status"] == "running":
            c.execute(
                text("""UPDATE semantic_caption_tasks SET requested_action=:action
                WHERE id=:id AND status='running'
                AND (requested_action IS NULL OR :action='terminate')"""),
                dict(id=identifier, action=action),
            )
        else:
            raise JobError("TASK_STATE_INVALID", "task is not controllable")


def settle(engine: Engine, task: str, run: str, error: str | None = None) -> None:
    with engine.begin() as c:
        acquire_writer(c)
        row = (
            c.execute(
                text("""SELECT * FROM semantic_caption_tasks
            WHERE id=:task AND active_run_id=:run AND status='running'"""),
                dict(task=task, run=run),
            )
            .mappings()
            .first()
        )
        if row is None:
            return
        remaining: int = c.execute(
            text("""SELECT count(*) FROM semantic_caption_windows
            WHERE task_id=:task AND status<>'succeeded'"""),
            {"task": task},
        ).scalar_one()
        action = row["requested_action"]
        remaining += c.execute(
            text("""SELECT count(*) FROM semantic_caption_samples
            WHERE task_id=:task AND status<>'completed'"""),
            {"task": task},
        ).scalar_one()
        status = decide_settlement(
            requested_action=action, has_remaining_work=bool(remaining), error_code=error
        )
        now = timestamp()
        caption_versions.settle_version(c, task, status, error)
        c.execute(
            text("""UPDATE semantic_caption_runs SET status=:status,finished_at=:now,
            error_code=:error WHERE id=:run AND status='running'"""),
            dict(run=run, status=status, now=now, error=error),
        )

        c.execute(
            text("""UPDATE semantic_caption_tasks SET status=:status,
            requested_action=NULL,error_code=:error,finished_at=:finished
            WHERE id=:task AND active_run_id=:run AND status='running'"""),
            dict(
                task=task,
                run=run,
                status=status,
                error=error,
                finished=now if status in ("completed", "terminated") else None,
            ),
        )
