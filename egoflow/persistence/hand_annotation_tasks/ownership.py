"""HandAnnotationTaskRepository ownership operations; transaction boundaries are owned here."""

import json
from typing import Any, cast

from sqlalchemy import Connection, Engine

from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskError,
)
from egoflow.persistence.common import rows
from egoflow.persistence.task_rows import HandExecution


def has_local_model(config_json: str) -> bool:
    """Only local tasks can be dispatched again after a restart."""
    identity = json.loads(config_json).get("local_model_identity")
    return (
        isinstance(identity, dict)
        and identity.get("backend") == "local_grpc"
        and identity.get("model_id") == "egohand"
    )


def _task(c: Connection, task_id: str) -> dict[str, Any]:
    found = rows(c, "SELECT * FROM hand_annotation_tasks WHERE id=:id", id=task_id)
    if not found:
        raise HandAnnotationTaskError("HAND_TASK_NOT_FOUND", "手部任务不存在")
    return found[0]


def fenced(engine: Engine, c: Connection, task_id: str, token: str) -> HandExecution:
    t = _task(c, task_id)
    if t["status"] != "running" or not rows(
        c,
        """SELECT id FROM
        hand_annotation_task_runs WHERE id=:id AND worker_token=:token""",
        id=t["active_run_id"],
        token=token,
    ):
        raise HandAnnotationTaskError("STALE_HAND_WORKER", "手部任务执行代次已失效")
    return cast(HandExecution, t)
