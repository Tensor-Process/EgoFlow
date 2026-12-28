"""Restore named inference checks omitted by SQLite's 0011 table reflection."""

from alembic import op
from sqlalchemy import text

revision = "0012_hand_inference_checks"
down_revision = "0011_hand_annotation_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    triggers = list(
        connection.execute(
            text(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                "AND sql LIKE '%hand_pose_annotations%'"
            )
        )
    )
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    with op.batch_alter_table("hand_pose_annotations", recreate="always") as batch:
        batch.create_check_constraint("hand_config_json", "json_valid(config_json)")
        batch.create_check_constraint(
            "hand_inference_status",
            "status IN ('submitting','remote','downloaded','succeeded','failed','unknown')",
        )
        batch.create_check_constraint(
            "hand_remote_identity",
            "status NOT IN ('remote','downloaded','succeeded') OR remote_job_id IS NOT NULL",
        )
        batch.create_check_constraint(
            "hand_downloaded_result",
            "status NOT IN ('downloaded','succeeded') OR raw_zip_asset_id IS NOT NULL",
        )
    for _, sql in triggers:
        op.execute(str(sql))


def downgrade() -> None:
    raise RuntimeError("hand inference validation cannot be removed")
