"""SemanticCaptionTaskRepository execution operations; transaction boundaries are owned here."""

from typing import Any

from sqlalchemy import Engine, text

from egoflow.core.errors import JobError


def claim(engine: Engine, task_id: str, run_id: str) -> dict[str, Any] | None:
    with engine.begin() as c:
        row = (
            c.execute(
                text("""SELECT w.* FROM semantic_caption_windows w
            JOIN semantic_caption_tasks t ON t.id=w.task_id
            WHERE t.id=:task AND t.active_run_id=:run AND t.status='running'
            AND t.requested_action IS NULL AND w.status='pending'
            ORDER BY w.position LIMIT 1"""),
                dict(task=task_id, run=run_id),
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        c.execute(
            text("""UPDATE semantic_caption_windows SET status='running',run_id=:run
            WHERE id=:id AND status='pending'"""),
            dict(id=row["id"], run=run_id),
        )
        return dict(row)


def finish_window(
    engine: Engine,
    identifier: str,
    run: str,
    normalization: str | None,
    cached: bool = False,
    error: str | None = None,
) -> None:
    identity_paths = (
        "schema_version",
        "video_sha256",
        "video_size_bytes",
        "range_start_us",
        "range_end_us",
        "task",
        "event",
        "sampling.target_fps",
        "sampling.max_frames",
        "generation.max_new_tokens",
        "generation.temperature",
        "generation.seed",
    )
    match_input = " AND ".join(
        f"json_extract(g.request_json,'$.{p}') IS "
        f"json_extract(semantic_caption_windows.input_json,'$.{p}')"
        for p in identity_paths
    )
    match_input += (
        " AND COALESCE(json_extract(g.request_json,'$.language'),'en') IS "
        "COALESCE(json_extract(semantic_caption_windows.input_json,'$.language'),'en')"
    )
    with engine.begin() as c:
        changed = c.execute(
            text(
                """UPDATE semantic_caption_windows SET status=:status,
            normalization_id=:normal,error_code=:error,cached=:cached WHERE id=:id
            AND run_id=:run AND status='running' AND EXISTS (
            SELECT 1 FROM semantic_caption_tasks t JOIN semantic_caption_runs r
            ON r.id=t.active_run_id WHERE t.id=semantic_caption_windows.task_id
            AND t.active_run_id=:run AND t.status='running' AND r.status='running')
            AND (:normal IS NULL OR EXISTS (
            SELECT 1 FROM caption_normalizations n
            JOIN caption_generations g ON g.id=n.generation_id
            JOIN model_inference_requests mr ON mr.id=g.request_id
            JOIN semantic_caption_tasks task ON task.id=semantic_caption_windows.task_id
            WHERE n.id=:normal AND g.generation_status='complete'
            AND mr.model_revision=task.model_revision AND """
                + match_input
                + "))"
            ),
            dict(
                id=identifier,
                run=run,
                normal=normalization,
                error=error,
                cached=int(cached),
                status="succeeded" if normalization else "failed",
            ),
        )
        if changed.rowcount != 1:
            raise JobError("STALE_TASK_OWNER", "caption run is no longer active")


def control_requested(engine: Engine, task: str, run: str) -> bool:
    with engine.connect() as c:
        return bool(
            c.execute(
                text("""SELECT 1 FROM semantic_caption_tasks
            WHERE id=:task AND active_run_id=:run AND status='running'
            AND requested_action IS NOT NULL"""),
                dict(task=task, run=run),
            ).first()
        )


def defer_window(engine: Engine, identifier: str, run: str) -> None:
    with engine.begin() as c:
        c.execute(
            text("""UPDATE semantic_caption_windows SET status='pending',run_id=NULL
            WHERE id=:id AND run_id=:run AND status='running' AND EXISTS (
            SELECT 1 FROM semantic_caption_tasks t WHERE t.id=semantic_caption_windows.task_id
            AND t.active_run_id=:run AND t.status='running')"""),
            dict(id=identifier, run=run),
        )
