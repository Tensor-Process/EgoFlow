"""CleaningTaskRepository ownership operations; transaction boundaries are owned here."""

from typing import Any, cast

from sqlalchemy import Connection

from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskError,
)
from egoflow.persistence.common import acquire_writer, rows
from egoflow.persistence.task_rows import CleaningExecution


def writer(c: Connection) -> None:
    acquire_writer(c)


def _task(c: Connection, task: str) -> dict[str, Any]:
    found = rows(c, "SELECT * FROM cleaning_tasks WHERE id=:id", id=task)
    if not found:
        raise CleaningTaskError("TASK_NOT_FOUND", "清洗任务不存在")
    return found[0]


def fenced(c: Connection, task: str, token: str) -> CleaningExecution:
    found = rows(
        c,
        """SELECT t.* FROM cleaning_tasks t JOIN cleaning_task_runs r ON r.id=t.active_run_id
        WHERE t.id=:id AND r.worker_token=:token AND t.status='running'
        AND r.status IN ('starting','running')""",
        id=task,
        token=token,
    )
    if not found:
        raise CleaningTaskError("STALE_WORKER", "执行代次已失效")
    return cast(CleaningExecution, found[0])
