"""Web-owned task runs and a shared, fenced local model inference journal."""

from alembic import op
from sqlalchemy import CheckConstraint, Column, ForeignKey, MetaData, String, Table, text

from egoflow.persistence.model_runtime_v1 import statements

revision = "0013_local_model_runtime"
down_revision = "0012_hand_inference_checks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if (
        op.get_bind()
        .execute(
            text("""SELECT id FROM hand_pose_annotations
    WHERE endpoint IS NOT json_extract(config_json,'$.api_base') LIMIT 1""")
        )
        .first()
    ):
        raise RuntimeError("cannot discard endpoint: historical configuration does not match")
    for table in ("cleaning_task_runs", "hand_annotation_task_runs", "pipeline_task_attempts"):
        op.execute(f"""ALTER TABLE {table} ADD COLUMN server_instance_id TEXT
        CHECK(server_instance_id IS NULL OR length(trim(server_instance_id))>0)""")
        op.execute(f"CREATE INDEX ix_{table}_server ON {table}(server_instance_id,status)")
        op.execute(f"""CREATE TRIGGER {table}_server_identity BEFORE UPDATE ON {table}
        WHEN NEW.server_instance_id IS NOT OLD.server_instance_id
        BEGIN SELECT RAISE(ABORT,'execution server identity is immutable'); END""")
    op.alter_column(
        "hand_annotation_task_runs", "health_json", new_column_name="runtime_snapshot_json"
    )
    op.execute("""CREATE TRIGGER hand_run_snapshot_insert BEFORE INSERT ON hand_annotation_task_runs
    WHEN NEW.runtime_snapshot_json IS NOT NULL AND (
      NOT json_valid(NEW.runtime_snapshot_json) OR json_type(NEW.runtime_snapshot_json)<>'object')
    BEGIN SELECT RAISE(ABORT,'invalid runtime snapshot'); END""")
    op.execute("""CREATE TRIGGER hand_run_snapshot_update BEFORE UPDATE ON hand_annotation_task_runs
    WHEN NEW.runtime_snapshot_json IS NOT NULL AND (
      NOT json_valid(NEW.runtime_snapshot_json) OR json_type(NEW.runtime_snapshot_json)<>'object')
    BEGIN SELECT RAISE(ABORT,'invalid runtime snapshot'); END""")
    for statement in statements():
        op.execute(statement)

    # Rebuild the referenced table with foreign_keys disabled by the migration runner.
    # Preserve all dependent triggers, updating only transport-specific checks below.
    c = op.get_bind()
    triggers = list(
        c.execute(
            text(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                "AND sql LIKE '%hand_pose_annotations%'"
            )
        )
    )
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    reflected = Table("hand_pose_annotations", MetaData(), autoload_with=c)
    # 0012 supplied named equivalents of all three original anonymous checks.
    for constraint in list(reflected.constraints):
        if isinstance(constraint, CheckConstraint) and constraint.name is None:
            reflected.constraints.remove(constraint)
    with op.batch_alter_table(
        "hand_pose_annotations", recreate="always", copy_from=reflected
    ) as batch:
        batch.drop_constraint("hand_inference_status", type_="check")
        batch.drop_constraint("hand_remote_identity", type_="check")
        batch.drop_column("endpoint")  # Already fixed in the immutable config_json snapshot.
        batch.add_column(Column("backend", String(), nullable=False, server_default="remote_http"))
        batch.add_column(
            Column(
                "inference_request_id",
                String(),
                ForeignKey("model_inference_requests.id", name="fk_hand_model_request"),
            )
        )
        batch.create_unique_constraint("uq_hand_model_request", ["inference_request_id"])
        batch.create_check_constraint(
            "hand_backend",
            """
          (backend='remote_http' AND inference_request_id IS NULL)
          OR (backend='local_grpc' AND remote_job_id IS NULL AND inference_request_id IS NOT NULL)
        """,
        )
        batch.create_check_constraint(
            "hand_inference_status",
            """
          (backend='remote_http' AND status IN
            ('submitting','remote','downloaded','succeeded','failed','unknown'))
          OR (backend='local_grpc' AND status IN
            ('submitting','running','result_ready','succeeded','failed','unknown'))
        """,
        )
        batch.create_check_constraint(
            "hand_remote_identity",
            """
          backend<>'remote_http' OR status NOT IN ('remote','downloaded','succeeded')
          OR remote_job_id IS NOT NULL
        """,
        )
        batch.create_check_constraint(
            "hand_local_result",
            """
          status<>'result_ready' OR raw_zip_asset_id IS NOT NULL
        """,
        )
    for name, sql in triggers:
        if name == "hand_identity_frozen":
            sql = str(sql).replace("OR NEW.endpoint<>OLD.endpoint", "")
            sql = sql.replace(
                "OR NEW.request_sha256<>OLD.request_sha256",
                """
              OR NEW.backend<>OLD.backend
              OR NEW.inference_request_id IS NOT OLD.inference_request_id
              OR NEW.request_sha256<>OLD.request_sha256""",
            )
        elif name == "hand_state_transition":
            sql = """CREATE TRIGGER hand_state_transition BEFORE UPDATE ON hand_pose_annotations
            WHEN NOT (
              (OLD.backend='remote_http' AND (
                (OLD.status='submitting' AND NEW.status IN ('remote','unknown','failed')) OR
                (OLD.status='unknown' AND NEW.status IN ('remote','failed')) OR
                (OLD.status='remote' AND NEW.status IN ('remote','downloaded','failed')) OR
                (OLD.status='downloaded' AND NEW.status IN ('downloaded','succeeded'))))
              OR (OLD.backend='local_grpc' AND (
                (OLD.status='submitting' AND NEW.status IN ('running','unknown','failed')) OR
                (OLD.status='unknown' AND NEW.status IN ('running','result_ready','failed')) OR
                (OLD.status='running' AND NEW.status IN
                  ('running','result_ready','unknown','failed')) OR
                (OLD.status='result_ready' AND NEW.status IN
                  ('result_ready','succeeded','failed')))))
            BEGIN SELECT RAISE(ABORT,'invalid hand inference state transition'); END"""
        op.execute(str(sql))
    for operation in ("INSERT", "UPDATE"):
        op.execute(f"""CREATE TRIGGER hand_local_request_{operation.lower()}
        BEFORE {operation} ON hand_pose_annotations WHEN NEW.backend='local_grpc' AND NOT EXISTS (
          SELECT 1 FROM model_inference_requests r WHERE r.id=NEW.inference_request_id
          AND r.task_type='hand_annotation' AND r.model_id='egohand'
          AND r.model_id=json_extract(NEW.config_json,'$.model_id')
          AND r.model_revision=json_extract(NEW.config_json,'$.model_revision')
          AND json(r.config_json)=json(NEW.config_json)
          AND json_extract(r.input_json,'$.video_sha256')=NEW.video_sha256
          AND json_extract(r.input_json,'$.intrinsics_sha256')=NEW.intrinsics_sha256
          AND EXISTS (SELECT 1 FROM hand_annotation_task_inputs i WHERE i.task_id=r.task_id
            AND i.dataset_item_id=NEW.dataset_item_id AND i.video_stream_id=NEW.video_stream_id
            AND i.calibration_id=NEW.calibration_id AND i.intrinsics_sha256=NEW.intrinsics_sha256)
          AND (NEW.status NOT IN ('result_ready','succeeded') OR r.status='succeeded')
          AND (NEW.status IN ('failed','unknown') OR EXISTS (
            SELECT 1 FROM hand_annotation_tasks t JOIN hand_annotation_task_runs a
              ON a.id=t.active_run_id
            WHERE t.id=r.task_id AND a.id=r.run_id AND a.task_id=t.id
            AND t.status='running' AND a.status='running'
            AND a.server_instance_id=r.server_instance_id)))
        BEGIN SELECT RAISE(ABORT,'local hand request does not match annotation'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting model inference history")
