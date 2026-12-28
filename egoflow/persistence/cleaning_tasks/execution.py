"""CleaningTaskRepository execution operations; transaction boundaries are owned here."""

from typing import Unpack, cast
from uuid import uuid4

from sqlalchemy import Connection, Engine, text

from egoflow.core.tasks import TaskRun
from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskError,
)
from egoflow.datasets.task_inputs import CleaningCheckpoint, CleaningTaskInput
from egoflow.operators.cleaning import CleaningDecision
from egoflow.persistence.cleaning_tasks import ownership
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.task_rows import CleaningExecution, WorkerRun


def run_token(engine: Engine, run_id: str) -> str:
    with engine.connect() as c:
        found = rows(c, "SELECT worker_token FROM cleaning_task_runs WHERE id=:id", id=run_id)
    return str(found[0]["worker_token"])


def run_status(engine: Engine, token: str) -> str:
    with engine.connect() as c:
        found = rows(
            c, "SELECT status FROM cleaning_task_runs WHERE worker_token=:token", token=token
        )
    return str(found[0]["status"])


def _new_run(c: Connection, task: str, now: str, server_instance_id: str | None = None) -> TaskRun:
    run, token = str(uuid4()), str(uuid4())
    n = rows(
        c,
        "SELECT coalesce(max(run_no),0)+1 AS n FROM cleaning_task_runs WHERE task_id=:id",
        id=task,
    )[0]["n"]
    c.execute(
        text("""INSERT INTO cleaning_task_runs
        (id,task_id,run_no,worker_token,status,server_instance_id)
        VALUES (:id,:task,:n,:token,'starting',:server)"""),
        dict(id=run, task=task, n=n, token=token, server=server_instance_id),
    )
    c.execute(
        text("""UPDATE cleaning_tasks SET status='running',phase='starting',active_run_id=:run,
        requested_action=NULL,pause_reason=NULL,last_error_code=NULL,updated_at=:now WHERE
        id=:id"""),
        dict(id=task, run=run, now=now),
    )
    return TaskRun(task, run, token)


def run_info(engine: Engine, token: str) -> WorkerRun:
    with engine.connect() as c:
        found = rows(c, "SELECT * FROM cleaning_task_runs WHERE worker_token=:token", token=token)
        if not found:
            raise CleaningTaskError("STALE_WORKER", "执行代次不存在")
        return cast(WorkerRun, found[0])


def acknowledge(engine: Engine, task: str, token: str, pid: int) -> None:
    now = timestamp()
    with engine.begin() as c:
        ownership.writer(c)
        t = ownership.fenced(c, task, token)
        c.execute(
            text("""UPDATE cleaning_task_runs SET status='running',worker_pid=:pid,
            started_at=:now,heartbeat_at=:now WHERE id=:id"""),
            dict(id=t["active_run_id"], pid=pid, now=now),
        )
        c.execute(
            text("""UPDATE cleaning_tasks SET
started_at=coalesce(started_at,:now),updated_at=:now,
            phase=CASE WHEN requested_action IS NULL THEN
            'scanning' ELSE phase END WHERE
            id=:id"""),
            dict(id=task, now=now),
        )
        # Recover interrupted scans before making their items pending again.
        c.execute(
            text("""UPDATE quality_scans SET status='failed',error_code='WORKER_INTERRUPTED',
            error_message='cleaning worker stopped',finished_at=:now WHERE status='running'
            AND id IN(SELECT scan_id FROM cleaning_items WHERE batch_id=:batch AND
            status='running')"""),
            dict(batch=t["batch_id"], now=now),
        )

        c.execute(
            text(
                "UPDATE cleaning_items SET "
                "status='pending',error_message=NULL,finished_at=NULL WHERE "
                "batch_id=:batch AND status IN ('running','error')"
            ),
            dict(batch=t["batch_id"]),
        )
        c.execute(
            text(
                "DELETE FROM cleaning_reasons WHERE code='EXECUTION_FAILED' AND "
                "item_id IN (SELECT id FROM "
                "cleaning_items WHERE batch_id=:batch AND status='pending')"
            ),
            dict(batch=t["batch_id"]),
        )
        c.execute(
            text("UPDATE cleaning_batches SET status='running' WHERE id=:id"),
            dict(id=t["batch_id"]),
        )


def next_input(engine: Engine, task: str, token: str) -> CleaningTaskInput | None:
    with engine.begin() as c:
        ownership.writer(c)
        t = ownership.fenced(c, task, token)
        c.execute(
            text("UPDATE cleaning_task_runs SET heartbeat_at=:now WHERE id=:id"),
            dict(id=t["active_run_id"], now=timestamp()),
        )
        if t["requested_action"]:
            return None
        found = rows(
            c,
            """SELECT ti.*,ci.path,ci.attempts FROM cleaning_task_inputs ti
            JOIN cleaning_items ci ON ci.id=ti.cleaning_item_id WHERE ti.task_id=:id AND
            ci.status='pending'
            ORDER BY ti.position LIMIT 1""",
            id=task,
        )
        if not found:
            return None
        item = found[0]
        c.execute(
            text("UPDATE cleaning_items SET status='running',started_at=:now WHERE id=:id"),
            dict(id=item["cleaning_item_id"], now=timestamp()),
        )
        return cast(CleaningTaskInput, item)


def item_update(
    engine: Engine, task: str, token: str, item: str, **values: Unpack[CleaningCheckpoint]
) -> None:
    if not values or not values.keys() <= CleaningCheckpoint.__optional_keys__:
        raise ValueError("invalid task checkpoint")
    with engine.begin() as c:
        ownership.writer(c)
        ownership.fenced(c, task, token)
        assignments = ",".join(f"{key}=:{key}" for key in values)
        c.execute(
            text(f"""UPDATE cleaning_items SET {assignments} WHERE id=:item AND status='running'
            AND id IN(SELECT cleaning_item_id FROM cleaning_task_inputs
            WHERE task_id=:task)"""),
            dict(**values, item=item, task=task),
        )


def finish_item(
    engine: Engine, task: str, token: str, item: str, decision: CleaningDecision, elapsed: float
) -> None:
    with engine.begin() as c:
        ownership.writer(c)
        t = ownership.fenced(c, task, token)
        for reason in decision.reasons:
            c.execute(
                text("INSERT INTO cleaning_reasons(item_id,code) VALUES (:item,:code)"),
                dict(item=item, code=reason),
            )
        changed = c.execute(
            text("""UPDATE cleaning_items SET
status=:status,keeper_id=:keeper,error_message=:error,
            elapsed_seconds=:elapsed,finished_at=:now WHERE
            id=:item AND batch_id=:batch
            AND status='running'"""),
            dict(
                status=decision.status,
                keeper=decision.keeper_id,
                error=decision.error_message,
                elapsed=elapsed,
                now=timestamp(),
                item=item,
                batch=t["batch_id"],
            ),
        ).rowcount
        if changed != 1:
            raise CleaningTaskError("STALE_ITEM", "样本不在执行状态")
        c.execute(
            text("UPDATE cleaning_task_runs SET heartbeat_at=:now,last_item_id=:item WHERE id=:id"),
            dict(id=t["active_run_id"], item=item, now=timestamp()),
        )


def execution(engine: Engine, task: str, token: str) -> CleaningExecution:
    with engine.connect() as c:
        return ownership.fenced(c, task, token)
