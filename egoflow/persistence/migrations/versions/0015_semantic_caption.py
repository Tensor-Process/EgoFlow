"""Durable caption windows, immutable raw results, normalization and live run fencing."""

from alembic import op
from sqlalchemy import text

revision = "0015_semantic_caption"
down_revision = "0014_local_result_resume"
branch_labels = None
depends_on = None


def upgrade() -> None:
    commands = [
        """CREATE TABLE semantic_caption_tasks (
        id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
        definition_sha256 TEXT NOT NULL,
        definition_json TEXT NOT NULL CHECK(json_valid(definition_json)),
        model_revision TEXT NOT NULL, active_run_id TEXT,
        status TEXT NOT NULL CHECK(status IN ('running','paused','completed','terminated')),
        requested_action TEXT CHECK(requested_action IN ('pause','terminate')),
        total INTEGER NOT NULL CHECK(total>0), created_at TEXT NOT NULL, started_at TEXT NOT NULL,
        finished_at TEXT, error_code TEXT,
        CHECK((status IN ('completed','terminated'))=(finished_at IS NOT NULL)))""",
        """CREATE UNIQUE INDEX ux_caption_active ON semantic_caption_tasks(status)
        WHERE status='running'""",
        """CREATE TABLE semantic_caption_runs (
        id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES semantic_caption_tasks(id),
        server_instance_id TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
        status TEXT NOT NULL CHECK(status IN
        ('running','completed','paused','terminated','interrupted')),
        error_code TEXT, CHECK((status<>'running')=(finished_at IS NOT NULL)))""",
        """CREATE TABLE caption_generations (
        id TEXT PRIMARY KEY, generation_key TEXT NOT NULL UNIQUE,
        request_id TEXT NOT NULL REFERENCES model_inference_requests(id),
        manifest_asset_id TEXT NOT NULL REFERENCES assets(id),
        request_json TEXT NOT NULL CHECK(json_valid(request_json)),
        artifacts_json TEXT NOT NULL CHECK(json_valid(artifacts_json)),
        generation_status TEXT NOT NULL
        CHECK(generation_status IN ('complete','truncated','empty')),
        created_at TEXT NOT NULL)""",
        """CREATE TABLE caption_normalizations (
        id TEXT PRIMARY KEY, generation_id TEXT NOT NULL REFERENCES caption_generations(id),
        normalization_key TEXT NOT NULL UNIQUE, parser_version TEXT NOT NULL,
        result_json TEXT NOT NULL CHECK(json_valid(result_json)), created_at TEXT NOT NULL)""",
        """CREATE TABLE caption_segments (
        normalization_id TEXT NOT NULL REFERENCES caption_normalizations(id),
        position INTEGER NOT NULL CHECK(position>=0),
        start_us INTEGER NOT NULL CHECK(start_us>=0), end_us INTEGER NOT NULL,
        description TEXT NOT NULL CHECK(length(description)>0),
        PRIMARY KEY(normalization_id,position), CHECK(end_us>start_us))""",
        """CREATE TABLE semantic_caption_windows (
        id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES semantic_caption_tasks(id),
        position INTEGER NOT NULL CHECK(position>=0),
        input_json TEXT NOT NULL CHECK(json_valid(input_json)),
        source_json TEXT NOT NULL CHECK(json_valid(source_json)),
        run_id TEXT REFERENCES semantic_caption_runs(id),
        status TEXT NOT NULL CHECK(status IN ('pending','running','succeeded','failed')),
        normalization_id TEXT REFERENCES caption_normalizations(id), error_code TEXT,
        cached INTEGER NOT NULL DEFAULT 0 CHECK(cached IN (0,1)),
        UNIQUE(task_id,position), CHECK((status='succeeded')=(normalization_id IS NOT NULL)))""",
        """CREATE TRIGGER caption_window_owner BEFORE UPDATE ON semantic_caption_windows
        WHEN NEW.status IN ('running','succeeded') AND NOT EXISTS (
        SELECT 1 FROM semantic_caption_tasks t JOIN semantic_caption_runs r ON r.id=t.active_run_id
        WHERE t.id=NEW.task_id AND r.task_id=t.id AND r.id=NEW.run_id
        AND r.status='running' AND t.status='running'
        AND (NEW.status='succeeded' OR t.requested_action IS NULL))
        BEGIN SELECT RAISE(ABORT,'stale caption window owner'); END""",
        """CREATE TRIGGER caption_window_identity BEFORE UPDATE ON semantic_caption_windows
        WHEN OLD.status='succeeded' OR NEW.id<>OLD.id OR NEW.task_id<>OLD.task_id
        OR NEW.position<>OLD.position OR NEW.input_json<>OLD.input_json
        OR NEW.source_json<>OLD.source_json
        BEGIN SELECT RAISE(ABORT,'caption window identity/result is immutable'); END""",
        """CREATE TRIGGER caption_generation_request BEFORE INSERT ON caption_generations
        WHEN NOT EXISTS (SELECT 1 FROM model_inference_requests r
        WHERE r.id=NEW.request_id AND r.status='succeeded' AND r.model_id='egocaptioner'
        AND r.task_type='semantic_annotation' AND r.result_manifest_asset_id=NEW.manifest_asset_id)
        BEGIN SELECT RAISE(ABORT,'caption generation requires durable inference'); END""",
        """CREATE TRIGGER caption_run_identity BEFORE UPDATE ON semantic_caption_runs
        WHEN NEW.id<>OLD.id OR NEW.task_id<>OLD.task_id
        OR NEW.server_instance_id<>OLD.server_instance_id OR NEW.started_at<>OLD.started_at
        OR OLD.status<>'running' OR NEW.status='running'
        BEGIN SELECT RAISE(ABORT,'caption run identity/terminal state is immutable'); END""",
        """CREATE TRIGGER caption_task_identity BEFORE UPDATE ON semantic_caption_tasks
        WHEN NEW.id<>OLD.id OR NEW.idempotency_key<>OLD.idempotency_key
        OR NEW.definition_sha256<>OLD.definition_sha256 OR NEW.definition_json<>OLD.definition_json
        OR NEW.model_revision<>OLD.model_revision OR NEW.total<>OLD.total
        OR NEW.created_at<>OLD.created_at OR NEW.started_at<>OLD.started_at
        OR OLD.status IN ('completed','terminated')
        BEGIN SELECT RAISE(ABORT,'caption task identity/terminal state is immutable'); END""",
    ]
    for command in commands:
        op.execute(command)
    for table in ("caption_generations", "caption_normalizations", "caption_segments"):
        for action in ("UPDATE", "DELETE"):
            op.execute(f"""CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table}
            BEGIN SELECT RAISE(ABORT,'caption results are immutable'); END""")
    for table in ("semantic_caption_tasks", "semantic_caption_runs", "semantic_caption_windows"):
        op.execute(f"""CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
        BEGIN SELECT RAISE(ABORT,'caption history is immutable'); END""")
    # Preserve the complete existing owner predicate; add the new local semantic owner branch.
    connection = op.get_bind()
    for name in ("model_request_scope", "model_request_live_owner"):
        sql: str = connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=:name"),
            {"name": name},
        ).scalar_one()
        marker = " BEGIN SELECT RAISE"
        if marker not in sql:
            raise RuntimeError("unexpected inference owner trigger")
        predicate, tail = sql.split(marker, 1)
        # Restrict only the NOT(owner) term; initial queue checks must remain unconditional.
        not_owner = predicate.index("NOT (")
        prefix = predicate[:not_owner]
        old_owner = predicate[not_owner + len("NOT (") :].rstrip()
        if not old_owner.endswith(")"):
            raise RuntimeError("unexpected owner predicate")
        old_owner = old_owner[:-1]
        action = (
            "t.requested_action IS NULL"
            if name == "model_request_scope"
            else "(NEW.status='succeeded' OR t.requested_action IS NULL)"
        )
        owner = f"""(NEW.task_type='semantic_annotation' AND NEW.model_id='egocaptioner'
        AND EXISTS (SELECT 1 FROM semantic_caption_tasks t
        JOIN semantic_caption_runs r ON r.id=t.active_run_id WHERE t.id=NEW.task_id
        AND r.id=NEW.run_id AND r.task_id=t.id AND t.status='running' AND r.status='running'
        AND r.server_instance_id=NEW.server_instance_id AND {action}))"""
        op.execute(f"DROP TRIGGER {name}")
        op.execute(prefix + "NOT (" + old_owner + " OR " + owner + ")" + marker + tail)


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of discarding caption history")
