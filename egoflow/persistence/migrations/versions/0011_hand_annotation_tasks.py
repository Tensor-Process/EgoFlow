"""Version-scoped hand tasks and immutable task-specific result bindings."""

from alembic import op
from sqlalchemy import Column, ForeignKey, String, text

revision = "0011_hand_annotation_tasks"
down_revision = "0010_cleaning_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    # SQLite table rebuilds must temporarily remove dependent triggers as well.
    triggers = list(
        connection.execute(
            text(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                "AND sql LIKE '%hand_pose_annotations%'"
            )
        )
    )
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    with op.batch_alter_table("hand_pose_annotations", recreate="always") as batch:
        batch.alter_column("batch_id", existing_type=String(), nullable=True)
        batch.alter_column("item_id", existing_type=String(), nullable=True)
        batch.add_column(
            Column(
                "dataset_item_id",
                String(),
                ForeignKey("dataset_version_items.id", name="fk_hand_dataset_item"),
            )
        )
        batch.create_check_constraint(
            "hand_source",
            "(batch_id IS NOT NULL AND item_id IS NOT NULL) OR dataset_item_id IS NOT NULL",
        )
    for name, sql in triggers:
        if name not in {"hand_input_accepted", "hand_identity_frozen"}:
            op.execute(str(sql))
    op.execute("""CREATE TRIGGER hand_input_accepted BEFORE INSERT ON hand_pose_annotations
    WHEN NEW.status<>'submitting' OR NOT (
      (NEW.dataset_item_id IS NULL AND EXISTS (
        SELECT 1 FROM cleaning_items i JOIN cleaning_batches b ON b.id=i.batch_id
        JOIN quality_scans q ON q.id=i.scan_id WHERE i.id=NEW.item_id
        AND i.batch_id=NEW.batch_id AND i.status='accepted' AND b.status='completed'
        AND q.status='succeeded' AND i.sha256=NEW.video_sha256
        AND q.source_revision_id=NEW.source_revision_id AND q.stream_id=NEW.video_stream_id))
      OR (NEW.dataset_item_id IS NOT NULL AND NEW.batch_id IS NULL AND NEW.item_id IS NULL
        AND EXISTS (SELECT 1 FROM dataset_version_items i
        JOIN dataset_versions v ON v.id=i.dataset_version_id
        JOIN streams s ON s.id=i.video_stream_id JOIN assets a ON a.id=s.asset_id
        WHERE i.id=NEW.dataset_item_id AND v.publication_state='published'
        AND i.source_revision_id=NEW.source_revision_id AND s.id=NEW.video_stream_id
        AND s.modality='rgb' AND a.sha256=NEW.video_sha256)))
    BEGIN SELECT RAISE(ABORT,'invalid hand input source'); END""")
    op.execute("""CREATE TRIGGER hand_identity_frozen BEFORE UPDATE ON hand_pose_annotations
    WHEN OLD.status IN ('succeeded','failed') OR NEW.id<>OLD.id
    OR NEW.batch_id IS NOT OLD.batch_id OR NEW.item_id IS NOT OLD.item_id
    OR NEW.dataset_item_id IS NOT OLD.dataset_item_id
    OR NEW.source_revision_id<>OLD.source_revision_id OR NEW.video_stream_id<>OLD.video_stream_id
    OR NEW.video_sha256<>OLD.video_sha256 OR NEW.calibration_id<>OLD.calibration_id
    OR NEW.intrinsics_sha256<>OLD.intrinsics_sha256 OR NEW.endpoint<>OLD.endpoint
    OR NEW.request_sha256<>OLD.request_sha256 OR NEW.config_json<>OLD.config_json
    OR NEW.created_at<>OLD.created_at
    OR (OLD.remote_job_id IS NOT NULL AND NEW.remote_job_id IS NOT OLD.remote_job_id)
    OR (OLD.raw_zip_asset_id IS NOT NULL AND NEW.raw_zip_asset_id IS NOT OLD.raw_zip_asset_id)
    BEGIN SELECT RAISE(ABORT,'hand input and published result are immutable'); END""")
    op.execute("""CREATE UNIQUE INDEX ux_hand_dataset_active
    ON hand_pose_annotations(dataset_item_id,request_sha256) WHERE status<>'failed'""")
    statements = """
    CREATE TABLE hand_annotation_tasks (
      id TEXT PRIMARY KEY NOT NULL, task_no INTEGER NOT NULL UNIQUE CHECK(task_no>0),
      version_id TEXT NOT NULL REFERENCES dataset_versions(id), label_snapshot TEXT NOT NULL,
      status TEXT NOT NULL CHECK(status IN ('running','paused','completed','terminated')),
      phase TEXT NOT NULL, requested_action TEXT CHECK(requested_action IN ('pause','terminate')),
      config_json TEXT NOT NULL CHECK(json_valid(config_json)), config_sha256 TEXT NOT NULL,
      submitted_count INTEGER NOT NULL CHECK(submitted_count>0),
      idempotency_key TEXT NOT NULL UNIQUE, request_sha256 TEXT NOT NULL,
      active_run_id TEXT, created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
      updated_at TEXT NOT NULL, pause_reason TEXT, last_error_code TEXT, error_detail TEXT
    );
    CREATE UNIQUE INDEX ux_hand_task_running ON hand_annotation_tasks((1))
      WHERE status='running';
    CREATE TABLE hand_annotation_task_runs (
      id TEXT PRIMARY KEY NOT NULL, task_id TEXT NOT NULL REFERENCES hand_annotation_tasks(id),
      worker_token TEXT NOT NULL UNIQUE, status TEXT NOT NULL, worker_pid INTEGER,
      started_at TEXT, finished_at TEXT, heartbeat_at TEXT, health_json TEXT,
      error_code TEXT, error_detail TEXT
    );
    CREATE TABLE hand_annotation_task_inputs (
      id TEXT PRIMARY KEY NOT NULL, task_id TEXT NOT NULL REFERENCES hand_annotation_tasks(id),
      dataset_item_id TEXT NOT NULL REFERENCES dataset_version_items(id),
      position INTEGER NOT NULL CHECK(position>=0), sample_name TEXT NOT NULL,
      source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
      recording_id TEXT NOT NULL REFERENCES recordings(id),
      video_stream_id TEXT NOT NULL REFERENCES streams(id),
      video_asset_id TEXT NOT NULL REFERENCES assets(id), video_sha256 TEXT NOT NULL,
      calibration_id TEXT NOT NULL REFERENCES camera_calibrations(id),
      intrinsics_sha256 TEXT NOT NULL,
      timeline_asset_id TEXT REFERENCES assets(id), duration_us INTEGER,
      status TEXT NOT NULL CHECK(status IN ('pending','running','succeeded','error','unknown')),
      annotation_id TEXT REFERENCES hand_pose_annotations(id),
      normalization_id TEXT REFERENCES hand_pose_normalizations(id),
      has_predictions INTEGER CHECK(has_predictions IN (0,1)),
      reused INTEGER NOT NULL DEFAULT 0 CHECK(reused IN (0,1)),
      error_code TEXT, UNIQUE(task_id,dataset_item_id), UNIQUE(task_id,position),
      CHECK(status<>'succeeded' OR (annotation_id IS NOT NULL AND normalization_id IS NOT NULL
        AND has_predictions IS NOT NULL))
    );
    CREATE TRIGGER hand_task_input_identity BEFORE UPDATE ON hand_annotation_task_inputs
    WHEN NEW.id<>OLD.id OR NEW.task_id<>OLD.task_id OR NEW.dataset_item_id<>OLD.dataset_item_id
      OR NEW.position<>OLD.position OR NEW.sample_name<>OLD.sample_name
      OR NEW.source_revision_id<>OLD.source_revision_id OR NEW.recording_id<>OLD.recording_id
      OR NEW.video_stream_id<>OLD.video_stream_id OR NEW.video_asset_id<>OLD.video_asset_id
      OR NEW.video_sha256<>OLD.video_sha256 OR NEW.calibration_id<>OLD.calibration_id
      OR NEW.intrinsics_sha256<>OLD.intrinsics_sha256 OR OLD.status='succeeded'
      OR (OLD.timeline_asset_id IS NOT NULL AND NEW.timeline_asset_id IS NOT OLD.timeline_asset_id)
    BEGIN SELECT RAISE(ABORT,'hand task input is immutable'); END;
    CREATE TRIGGER hand_task_input_scope BEFORE INSERT ON hand_annotation_task_inputs
    WHEN EXISTS (SELECT 1 FROM hand_annotation_task_runs WHERE task_id=NEW.task_id)
      OR NOT EXISTS (SELECT 1 FROM hand_annotation_tasks t
      JOIN dataset_version_items i ON i.dataset_version_id=t.version_id
      JOIN streams s ON s.id=i.video_stream_id JOIN assets a ON a.id=s.asset_id
      JOIN camera_calibrations c ON c.id=NEW.calibration_id
      WHERE t.id=NEW.task_id AND t.status='running' AND t.phase='starting'
      AND i.id=NEW.dataset_item_id AND i.source_revision_id=NEW.source_revision_id
      AND i.recording_id=NEW.recording_id AND i.video_stream_id=NEW.video_stream_id
      AND a.id=NEW.video_asset_id AND a.sha256=NEW.video_sha256
      AND c.content_sha256=NEW.intrinsics_sha256
      AND NEW.position<t.submitted_count AND NEW.status='pending')
    BEGIN SELECT RAISE(ABORT,'hand task membership is sealed'); END;
    CREATE TRIGGER hand_task_result_scope BEFORE UPDATE ON hand_annotation_task_inputs
    WHEN (NEW.annotation_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM hand_pose_annotations a WHERE a.id=NEW.annotation_id
      AND a.video_stream_id=NEW.video_stream_id AND a.video_sha256=NEW.video_sha256
      AND a.calibration_id=NEW.calibration_id AND a.intrinsics_sha256=NEW.intrinsics_sha256))
      OR (NEW.normalization_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM hand_pose_normalizations n JOIN hand_pose_annotations a ON a.id=n.annotation_id
      WHERE n.id=NEW.normalization_id AND a.id=NEW.annotation_id AND a.status='succeeded'))
    BEGIN SELECT RAISE(ABORT,'hand task result does not match input'); END;
    CREATE TRIGGER hand_task_identity BEFORE UPDATE ON hand_annotation_tasks
    WHEN NEW.id<>OLD.id OR NEW.task_no<>OLD.task_no OR NEW.version_id<>OLD.version_id
      OR NEW.label_snapshot<>OLD.label_snapshot OR NEW.config_json<>OLD.config_json
      OR NEW.config_sha256<>OLD.config_sha256 OR NEW.submitted_count<>OLD.submitted_count
      OR NEW.idempotency_key<>OLD.idempotency_key OR NEW.request_sha256<>OLD.request_sha256
      OR NEW.created_at<>OLD.created_at OR OLD.status IN ('completed','terminated')
      OR (OLD.started_at IS NOT NULL AND NEW.started_at IS NOT OLD.started_at)
    BEGIN SELECT RAISE(ABORT,'hand task identity is immutable'); END;
    """
    import sqlite3

    statement = ""
    for line in statements.splitlines():
        statement += line + "\n"
        if sqlite3.complete_statement(statement):
            op.execute(statement)
            statement = ""
    for table in (
        "hand_annotation_tasks",
        "hand_annotation_task_inputs",
        "hand_annotation_task_runs",
    ):
        op.execute(f"""CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table}
        BEGIN SELECT RAISE(ABORT,'hand task history is immutable'); END""")


def downgrade() -> None:
    raise RuntimeError("hand annotation task history cannot be downgraded")
