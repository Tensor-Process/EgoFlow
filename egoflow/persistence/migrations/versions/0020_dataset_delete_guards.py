"""Only allow sealed children to be removed after deleting their parent dataset."""

from alembic import op

from egoflow.persistence.dataset_delete_v1 import delete_guards

revision = "0020_dataset_delete_guards"
down_revision = "0019_dataset_delete"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A missing parent is possible only inside the transaction deferring the FK.
    # Previously hidden datasets still have a parent and must remain sealed.
    for statement in delete_guards("NOT EXISTS (SELECT 1 FROM datasets d WHERE d.id=v.dataset_id)"):
        op.execute(statement)
    # Deferring foreign keys must not allow removing the version before its
    # members to bypass the membership guard while the dataset still exists.
    op.execute("""CREATE TRIGGER gallery_sealed_version_delete BEFORE DELETE ON dataset_versions
        WHEN OLD.publication_state IN ('published','aborted')
          AND EXISTS (SELECT 1 FROM datasets WHERE id=OLD.dataset_id)
        BEGIN SELECT RAISE(ABORT,'dataset version is sealed'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve dataset history")
