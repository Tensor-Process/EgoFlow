"""Dataset collections and immutable first-frame thumbnail publications."""

from alembic import op

from egoflow.persistence.gallery_v1 import statements

revision = "0009_dataset_gallery"
down_revision = "0008_hand_pose"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for statement in statements():
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting dataset history")
