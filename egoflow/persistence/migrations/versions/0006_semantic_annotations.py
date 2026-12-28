"""新增 Responses 视频语义标注历史与动作标签，不改动清洗结果。"""

from alembic import op

from egoflow.persistence.semantic_v1 import TABLES

revision = "0006_semantic_annotations"
down_revision = "0005_cleaned_batch_sealing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
        op.execute(f"""CREATE TRIGGER {table.name}_no_delete BEFORE DELETE ON {table.name}
        BEGIN SELECT RAISE(ABORT,'semantic history is immutable'); END""")
    op.execute("""CREATE TRIGGER semantic_input_accepted BEFORE INSERT ON semantic_annotations
    WHEN NEW.status<>'running' OR NOT EXISTS (
      SELECT 1 FROM cleaning_items i JOIN cleaning_batches b ON b.id=i.batch_id
      JOIN quality_scans q ON q.id=i.scan_id
      WHERE i.id=NEW.item_id AND i.batch_id=NEW.batch_id AND i.status='accepted'
      AND b.status='completed' AND q.status='succeeded'
      AND i.sha256=NEW.video_sha256 AND q.source_revision_id=NEW.source_revision_id
      AND q.recording_id=NEW.recording_id AND q.stream_id=NEW.video_stream_id)
    BEGIN SELECT RAISE(ABORT,'semantic input must be a sealed accepted member'); END""")
    op.execute("""CREATE TRIGGER semantic_annotations_frozen BEFORE UPDATE ON semantic_annotations
    WHEN OLD.status<>'running' OR NEW.id<>OLD.id OR NEW.batch_id<>OLD.batch_id
    OR NEW.item_id<>OLD.item_id OR NEW.source_revision_id<>OLD.source_revision_id
    OR NEW.recording_id<>OLD.recording_id OR NEW.video_stream_id<>OLD.video_stream_id
    OR NEW.video_sha256<>OLD.video_sha256 OR NEW.operator_version<>OLD.operator_version
    OR NEW.prompt_version<>OLD.prompt_version OR NEW.config_sha256<>OLD.config_sha256
    OR NEW.config_json<>OLD.config_json OR NEW.request_sha256<>OLD.request_sha256
    OR NEW.evidence_json<>OLD.evidence_json OR NEW.requested_model<>OLD.requested_model
    OR NEW.created_at<>OLD.created_at
    BEGIN SELECT RAISE(ABORT,'semantic identity or terminal result is immutable'); END""")
    op.execute("""CREATE TRIGGER semantic_actions_running BEFORE INSERT ON semantic_actions
    WHEN NOT EXISTS (SELECT 1 FROM semantic_annotations
      WHERE id=NEW.annotation_id AND status='running')
    BEGIN SELECT RAISE(ABORT,'annotation is not running'); END""")
    op.execute("""CREATE TRIGGER semantic_actions_no_update BEFORE UPDATE ON semantic_actions
    BEGIN SELECT RAISE(ABORT,'semantic actions are immutable'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting semantic history")
