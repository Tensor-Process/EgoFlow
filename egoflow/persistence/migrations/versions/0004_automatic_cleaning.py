"""新增自动清洗批次和排除原因，不重写既有目录/质检历史。"""

from alembic import op

from egoflow.persistence.cleaning_v1 import TABLES

revision = "0004_automatic_cleaning"
down_revision = "0003_video_quality"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
    op.execute("""CREATE TRIGGER cleaning_batch_frozen BEFORE UPDATE ON cleaning_batches
    WHEN NEW.id<>OLD.id OR NEW.root_path<>OLD.root_path OR NEW.config_json<>OLD.config_json
    OR NEW.config_sha256<>OLD.config_sha256 OR NEW.policy_version<>OLD.policy_version
    OR NEW.total<>OLD.total OR NEW.created_at<>OLD.created_at
    BEGIN SELECT RAISE(ABORT,'cleaning inputs are immutable'); END""")
    op.execute("""CREATE TRIGGER cleaning_item_frozen BEFORE UPDATE ON cleaning_items
    WHEN OLD.status IN ('accepted','rejected','error') OR NEW.id<>OLD.id
    OR NEW.batch_id<>OLD.batch_id OR NEW.path<>OLD.path OR NEW.position<>OLD.position
    OR NEW.relative_path<>OLD.relative_path OR NEW.adapter<>OLD.adapter
    BEGIN SELECT RAISE(ABORT,'cleaning identity or terminal result is immutable'); END""")
    op.execute("""CREATE TRIGGER cleaning_reason_running BEFORE INSERT ON cleaning_reasons
    WHEN NOT EXISTS (SELECT 1 FROM cleaning_items WHERE id=NEW.item_id AND status='running')
    BEGIN SELECT RAISE(ABORT,'cleaning item is not running'); END""")
    for table in TABLES:
        op.execute(f"""CREATE TRIGGER {table.name}_no_delete BEFORE DELETE ON {table.name}
        BEGIN SELECT RAISE(ABORT,'cleaning history is immutable'); END""")
    op.execute("""CREATE TRIGGER cleaning_reasons_no_update BEFORE UPDATE ON cleaning_reasons
    BEGIN SELECT RAISE(ABORT,'cleaning reasons are immutable'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting cleaning history")
