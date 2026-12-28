"""Immutable calibrations and recoverable remote hand reconstruction."""

from alembic import op

from egoflow.persistence.hand_pose_v1 import TABLES

revision = "0008_hand_pose"
down_revision = "0007_pipeline_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
        op.execute(f"""CREATE TRIGGER {table.name}_no_delete BEFORE DELETE ON {table.name}
        BEGIN SELECT RAISE(ABORT,'hand annotation history is immutable'); END""")
        if table.name != "hand_pose_annotations":
            op.execute(f"""CREATE TRIGGER {table.name}_no_update BEFORE UPDATE ON {table.name}
            BEGIN SELECT RAISE(ABORT,'hand annotation history is immutable'); END""")
    op.execute("""CREATE TRIGGER calibration_binding_video
    BEFORE INSERT ON video_calibration_bindings
    WHEN NOT EXISTS (SELECT 1 FROM streams WHERE id=NEW.video_stream_id AND modality='rgb')
    OR (NEW.supersedes_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM video_calibration_bindings WHERE id=NEW.supersedes_id
      AND video_stream_id=NEW.video_stream_id))
    BEGIN SELECT RAISE(ABORT,'invalid video calibration binding'); END""")
    op.execute("""CREATE TRIGGER hand_input_accepted BEFORE INSERT ON hand_pose_annotations
    WHEN NEW.status<>'submitting' OR NOT EXISTS (
      SELECT 1 FROM cleaning_items i JOIN cleaning_batches b ON b.id=i.batch_id
      JOIN quality_scans q ON q.id=i.scan_id
      WHERE i.id=NEW.item_id AND i.batch_id=NEW.batch_id AND i.status='accepted'
      AND b.status='completed' AND q.status='succeeded' AND i.sha256=NEW.video_sha256
      AND q.source_revision_id=NEW.source_revision_id AND q.stream_id=NEW.video_stream_id)
    BEGIN SELECT RAISE(ABORT,'hand input must be a sealed accepted member'); END""")
    op.execute("""CREATE TRIGGER hand_identity_frozen BEFORE UPDATE ON hand_pose_annotations
    WHEN OLD.status IN ('succeeded','failed') OR NEW.id<>OLD.id OR NEW.batch_id<>OLD.batch_id
    OR NEW.item_id<>OLD.item_id OR NEW.source_revision_id<>OLD.source_revision_id
    OR NEW.video_stream_id<>OLD.video_stream_id OR NEW.video_sha256<>OLD.video_sha256
    OR NEW.calibration_id<>OLD.calibration_id OR NEW.intrinsics_sha256<>OLD.intrinsics_sha256
    OR NEW.endpoint<>OLD.endpoint OR NEW.request_sha256<>OLD.request_sha256
    OR NEW.config_json<>OLD.config_json OR NEW.created_at<>OLD.created_at
    OR (OLD.remote_job_id IS NOT NULL AND NEW.remote_job_id IS NOT OLD.remote_job_id)
    OR (OLD.raw_zip_asset_id IS NOT NULL AND NEW.raw_zip_asset_id IS NOT OLD.raw_zip_asset_id)
    BEGIN SELECT RAISE(ABORT,'hand input and published result are immutable'); END""")
    op.execute("""CREATE TRIGGER hand_state_transition BEFORE UPDATE ON hand_pose_annotations
    WHEN NOT (
      (OLD.status='submitting' AND NEW.status IN ('remote','unknown','failed')) OR
      (OLD.status='unknown' AND NEW.status IN ('remote','failed')) OR
      (OLD.status='remote' AND NEW.status IN ('remote','downloaded','failed')) OR
      (OLD.status='downloaded' AND NEW.status IN ('downloaded','succeeded')))
    BEGIN SELECT RAISE(ABORT,'invalid hand inference state transition'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting hand annotation history")
