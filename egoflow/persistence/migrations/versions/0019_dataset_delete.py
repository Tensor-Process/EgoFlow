"""Allow removal of a whole dataset while keeping live versions and tasks sealed."""

from alembic import op
from sqlalchemy import text

from egoflow.persistence.dataset_delete_v1 import delete_guards

revision = "0019_dataset_delete"
down_revision = "0018_egodex_native"
branch_labels = None
depends_on = None


def _preserve_shared_hand_results() -> None:
    # A stream's inference can be reused by other datasets. Keep the immutable
    # input UUID as provenance after its membership goes away. hand_input_accepted
    # still validates the published member on insert, hand_identity_frozen on update.
    triggers = list(
        op.get_bind().execute(
            text(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                "AND sql LIKE '%hand_pose_annotations%'"
            )
        )
    )
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    with op.batch_alter_table("hand_pose_annotations", recreate="always") as batch:
        batch.drop_constraint("fk_hand_dataset_item", type_="foreignkey")
    for _, sql in triggers:
        op.execute(str(sql))


def upgrade() -> None:
    _preserve_shared_hand_results()
    # Avoid a full scan of every other dataset for each member's FK checks.
    for table, column in (
        ("dataset_version_items", "origin_item_id"),
        ("dataset_version_items", "cleaning_item_id"),
        ("cleaning_items", "keeper_id"),
        ("cleaning_task_inputs", "input_dataset_item_id"),
        ("hand_annotation_task_inputs", "dataset_item_id"),
        ("semantic_caption_samples", "input_item_id"),
        ("semantic_caption_clips", "input_item_id"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column])
    for statement in delete_guards(
        "EXISTS (SELECT 1 FROM datasets d WHERE d.id=v.dataset_id AND d.deleted_at IS NOT NULL)"
    ):
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to recover deleted dataset memberships")
