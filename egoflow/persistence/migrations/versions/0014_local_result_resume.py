"""Allow normalization of a fenced, durable local result after its original run ended."""

from alembic import op
from sqlalchemy import text

revision = "0014_local_result_resume"
down_revision = "0013_local_model_runtime"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    for suffix in ("insert", "update"):
        name = "hand_local_request_" + suffix
        sql: str = connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type='trigger' AND name=:name"),
            dict(name=name),
        ).scalar_one()
        before = "NEW.status IN ('failed','unknown') OR EXISTS"
        after = """NEW.status IN ('failed','unknown') OR
          (NEW.status IN ('result_ready','succeeded') AND EXISTS (
            SELECT 1 FROM hand_annotation_tasks current_task
            JOIN hand_annotation_task_runs current_run ON current_run.id=current_task.active_run_id
            WHERE current_task.id=r.task_id AND current_task.status='running'
            AND current_run.task_id=current_task.id AND current_run.status='running'))
          OR EXISTS"""
        if sql.count(before) != 1:
            raise RuntimeError("unexpected local hand request trigger")
        # result_ready/succeeded still require a succeeded journal entry with matching
        # immutable input and config. Only new inference needs the original live owner.
        op.execute(f"DROP TRIGGER {name}")
        op.execute(sql.replace(before, after))


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of changing inference history")
