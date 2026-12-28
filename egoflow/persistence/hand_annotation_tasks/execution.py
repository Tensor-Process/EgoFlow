"""HandAnnotationTaskRepository execution operations; transaction boundaries are owned here."""

import json
from typing import Any, Unpack, cast

from sqlalchemy import Engine, text

from egoflow.datasets.contracts import Asset
from egoflow.datasets.task_inputs import HandAnnotationInput, HandInputUpdate
from egoflow.persistence.annotation_assets import get_asset, register_asset
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.hand_annotation_tasks import ownership
from egoflow.persistence.task_rows import HandExecution, WorkerRun


def run_token(engine: Engine, run_id: str) -> str:
    with engine.connect() as c:
        values = rows(
            c, "SELECT worker_token FROM hand_annotation_task_runs WHERE id=:id", id=run_id
        )
    return str(values[0]["worker_token"])


def run_status(engine: Engine, token: str) -> str:
    with engine.connect() as c:
        values = rows(
            c,
            "SELECT status FROM hand_annotation_task_runs WHERE worker_token=:token",
            token=token,
        )
    return str(values[0]["status"])


def run_info(engine: Engine, token: str) -> WorkerRun:
    with engine.connect() as c:
        found = rows(
            c, "SELECT * FROM hand_annotation_task_runs WHERE worker_token=:token", token=token
        )[0]
        return cast(WorkerRun, found)


def execution(engine: Engine, task_id: str, token: str) -> HandExecution:
    with engine.connect() as c:
        return ownership.fenced(engine, c, task_id, token)


def asset(engine: Engine, asset_id: str) -> Asset:
    with engine.connect() as c:
        return get_asset(c, asset_id)


def register_timeline(engine: Engine, asset: Asset) -> None:
    with engine.begin() as c:
        register_asset(c, asset)


def acknowledge(engine: Engine, task_id: str, token: str, pid: int) -> None:
    with engine.begin() as c:
        t = ownership.fenced(engine, c, task_id, token)
        c.execute(
            text("""UPDATE hand_annotation_task_runs SET status='running',worker_pid=:pid,
            started_at=:now,heartbeat_at=:now WHERE id=:id"""),
            dict(id=t["active_run_id"], pid=pid, now=timestamp()),
        )
        if not t["requested_action"]:
            c.execute(
                text("UPDATE hand_annotation_tasks SET phase=:phase WHERE id=:id"),
                dict(id=task_id, phase="loading_model"),
            )


def checked(engine: Engine, task_id: str, token: str, health: dict[str, Any]) -> None:
    with engine.begin() as c:
        t = ownership.fenced(engine, c, task_id, token)
        c.execute(
            text("UPDATE hand_annotation_task_runs SET runtime_snapshot_json=:health WHERE id=:id"),
            dict(health=json.dumps(health), id=t["active_run_id"]),
        )
        c.execute(
            text("""UPDATE hand_annotation_tasks SET pause_reason=NULL,
            last_error_code=NULL,error_detail=NULL,updated_at=:now WHERE id=:id"""),
            dict(now=timestamp(), id=task_id),
        )


def next_input(engine: Engine, task_id: str, token: str) -> HandAnnotationInput | None:
    with engine.begin() as c:
        t = ownership.fenced(engine, c, task_id, token)
        if t["requested_action"]:
            return None
        values = rows(
            c,
            "SELECT * FROM hand_annotation_task_inputs WHERE task_id=:id "
            "AND status='pending' ORDER BY position LIMIT 1",
            id=task_id,
        )
        if not values:
            return None
        c.execute(
            text("UPDATE hand_annotation_task_inputs SET status='running' WHERE id=:id"),
            dict(id=values[0]["id"]),
        )
        c.execute(
            text("""UPDATE hand_annotation_tasks SET phase='annotating',
            started_at=coalesce(started_at,:now),updated_at=:now WHERE id=:id"""),
            dict(id=task_id, now=timestamp()),
        )
        return cast(HandAnnotationInput, values[0])


def update_input(
    engine: Engine, task_id: str, token: str, input_id: str, **values: Unpack[HandInputUpdate]
) -> None:
    if not values or not values.keys() <= HandInputUpdate.__optional_keys__:
        raise ValueError("invalid input update")
    with engine.begin() as c:
        t = ownership.fenced(engine, c, task_id, token)
        c.execute(
            text(
                "UPDATE hand_annotation_task_inputs SET "
                + ",".join(f"{key}=:{key}" for key in values)
                + " WHERE id=:input AND task_id=:task"
            ),
            dict(values, input=input_id, task=task_id),
        )
        c.execute(
            text("UPDATE hand_annotation_task_runs SET heartbeat_at=:now WHERE id=:id"),
            dict(now=timestamp(), id=t["active_run_id"]),
        )
