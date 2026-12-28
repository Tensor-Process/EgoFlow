"""Persist fixed workflow jobs and independent task attempts."""

from alembic import op

from egoflow.persistence.jobs_v1 import TABLES

revision = "0007_pipeline_jobs"
down_revision = "0006_semantic_annotations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
        op.execute(f"""CREATE TRIGGER {table.name}_no_delete BEFORE DELETE ON {table.name}
        BEGIN SELECT RAISE(ABORT,'pipeline history cannot be deleted'); END""")
    op.execute("""CREATE TRIGGER pipeline_plan_frozen BEFORE UPDATE ON pipeline_jobs
    WHEN NEW.id<>OLD.id OR NEW.definition_sha256<>OLD.definition_sha256
    OR NEW.definition_json<>OLD.definition_json OR NEW.scope_id<>OLD.scope_id
    OR NEW.label<>OLD.label OR NEW.total<>OLD.total OR NEW.created_at<>OLD.created_at
    BEGIN SELECT RAISE(ABORT,'pipeline plan is immutable'); END""")
    op.execute("""CREATE TRIGGER pipeline_task_input_frozen BEFORE UPDATE ON pipeline_tasks
    WHEN NEW.id<>OLD.id OR NEW.job_id<>OLD.job_id OR NEW.position<>OLD.position
    OR NEW.inputs_json<>OLD.inputs_json OR OLD.status='succeeded'
    BEGIN SELECT RAISE(ABORT,'pipeline inputs and successful tasks are immutable'); END""")
    op.execute("""CREATE TRIGGER pipeline_attempt_terminal BEFORE UPDATE ON pipeline_task_attempts
    WHEN OLD.status<>'running' OR NEW.id<>OLD.id OR NEW.task_id<>OLD.task_id
    OR NEW.created_at<>OLD.created_at
    BEGIN SELECT RAISE(ABORT,'pipeline attempt history is immutable'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting pipeline history")
