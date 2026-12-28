"""完成批次封存成员与元数据；复用现有清洗表，不创建快照表。"""

from alembic import op

revision = "0005_cleaned_batch_sealing"
down_revision = "0004_automatic_cleaning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TRIGGER cleaning_completed_immutable BEFORE UPDATE ON cleaning_batches
    WHEN OLD.status='completed'
    BEGIN SELECT RAISE(ABORT,'completed cleaning batch is sealed'); END""")
    op.execute("""CREATE TRIGGER cleaning_completion_complete BEFORE UPDATE ON cleaning_batches
    WHEN NEW.status='completed' BEGIN
      SELECT CASE WHEN NEW.finished_at IS NULL OR
        (SELECT COUNT(*) FROM cleaning_items WHERE batch_id=NEW.id)<>NEW.total OR
        EXISTS (SELECT 1 FROM cleaning_items WHERE batch_id=NEW.id AND
          (status IN ('pending','running') OR position>=NEW.total))
      THEN RAISE(ABORT,'cleaning batch has incomplete membership') END;
    END""")
    op.execute("""CREATE TRIGGER cleaning_membership_fixed BEFORE INSERT ON cleaning_items
    WHEN NOT EXISTS (SELECT 1 FROM cleaning_batches WHERE id=NEW.batch_id AND status='queued')
      OR NEW.position >= (SELECT total FROM cleaning_batches WHERE id=NEW.batch_id)
      OR (SELECT COUNT(*) FROM cleaning_items WHERE batch_id=NEW.batch_id) >=
         (SELECT total FROM cleaning_batches WHERE id=NEW.batch_id)
    BEGIN SELECT RAISE(ABORT,'cleaning batch membership is fixed'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of unsealing cleaning history")
