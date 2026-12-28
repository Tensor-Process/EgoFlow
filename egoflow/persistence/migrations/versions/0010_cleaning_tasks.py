"""Versioned local cleaning tasks and explicit dataset publication lifecycle."""

from alembic import op

from egoflow.persistence.cleaning_tasks_v1 import statements

revision = "0010_cleaning_tasks"
down_revision = "0009_dataset_gallery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in statements():
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("cleaning task history cannot be downgraded")
