"""SemanticCaptionTaskRepository admission operations; transaction boundaries are owned here."""

import json
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from egoflow.core.contracts import content_digest
from egoflow.core.errors import JobError
from egoflow.core.tasks import TaskRun
from egoflow.persistence import caption_versions
from egoflow.persistence.common import timestamp


def prior_plan(engine: Engine, key: str) -> tuple[str, str] | None:
    with engine.connect() as c:
        row = c.execute(
            text("""SELECT dt.result_mode, json_extract(t.definition_json,'$.planner_version')
            FROM semantic_caption_tasks t
            JOIN semantic_caption_dataset_tasks dt ON dt.task_id=t.id
            WHERE t.idempotency_key=:key"""),
            dict(key=key),
        ).first()
        return (row[0], row[1]) if row else None


def existing(engine: Engine, key: str, definition: dict[str, Any]) -> str | None:
    with engine.connect() as c:
        row = (
            c.execute(
                text("""SELECT id,definition_sha256 FROM semantic_caption_tasks
            WHERE idempotency_key=:key"""),
                {"key": key},
            )
            .mappings()
            .first()
        )
    if row and row["definition_sha256"] != content_digest(definition):
        raise JobError("IDEMPOTENCY_CONFLICT", "idempotency key has different inputs")
    return str(row["id"]) if row else None


def create(
    engine: Engine,
    identifier: str,
    definition: dict[str, Any],
    server_id: str,
    windows: list[dict[str, Any]],
) -> TaskRun:
    run, now = str(uuid4()), timestamp()
    with engine.begin() as c:
        c.execute(
            text("""INSERT INTO semantic_caption_tasks
            (id,idempotency_key,definition_sha256,definition_json,model_revision,status,
             total,created_at,started_at) VALUES (:id,:key,:sha,:definition,:revision,'running',
             :total,:now,:now)"""),
            dict(
                id=identifier,
                key=definition["idempotency_key"],
                sha=content_digest(definition),
                definition=json.dumps(definition),
                revision=definition["model_revision"],
                total=len(windows),
                now=now,
            ),
        )
        caption_versions.reserve(c, identifier, definition)
        c.execute(
            text("""INSERT INTO semantic_caption_runs
            (id,task_id,server_instance_id,started_at,status)
            VALUES (:id,:task,:server,:now,'running')"""),
            dict(id=run, task=identifier, server=server_id, now=now),
        )
        c.execute(
            text("UPDATE semantic_caption_tasks SET active_run_id=:run WHERE id=:id"),
            dict(id=identifier, run=run),
        )
        for position, window in enumerate(windows):
            c.execute(
                text("""INSERT INTO semantic_caption_windows
                (id,task_id,position,input_json,source_json,status)
                VALUES (:id,:task,:position,:input,:source,'pending')"""),
                dict(
                    id=str(uuid4()),
                    task=identifier,
                    position=position,
                    input=json.dumps(window["input"]),
                    source=json.dumps(window["source"]),
                ),
            )
    return TaskRun(identifier, run)


def resume(engine: Engine, identifier: str, server_id: str) -> TaskRun:
    run, now = str(uuid4()), timestamp()
    with engine.begin() as c:
        result = c.execute(
            text("""UPDATE semantic_caption_tasks SET status='running',
            active_run_id=:run,requested_action=NULL,error_code=NULL
            WHERE id=:id AND status='paused'"""),
            dict(id=identifier, run=run),
        )
        if result.rowcount != 1:
            raise JobError("TASK_STATE_INVALID", "only paused tasks can resume")
        c.execute(
            text("""INSERT INTO semantic_caption_runs
            (id,task_id,server_instance_id,started_at,status)
            VALUES (:run,:task,:server,:now,'running')"""),
            dict(run=run, task=identifier, server=server_id, now=now),
        )
        c.execute(
            text("""UPDATE semantic_caption_windows SET status='pending',error_code=NULL,
            run_id=NULL WHERE task_id=:task AND status IN ('failed','running')"""),
            dict(task=identifier),
        )
    return TaskRun(identifier, run)
