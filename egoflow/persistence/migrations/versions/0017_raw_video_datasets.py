"""Allow video-only datasets without changing existing versions or memberships."""

import re

from alembic import op
from sqlalchemy import text

revision = "0017_raw_video_datasets"
down_revision = "0016_caption_dataset_versions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    c = op.get_bind()
    triggers = [
        (str(name), str(sql))
        for name, sql in c.execute(
            text(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND sql LIKE '%datasets%'"
            )
        )
    ]
    indexes = [
        str(row[0])
        for row in c.execute(
            text(
                "SELECT sql FROM sqlite_master WHERE type='index' "
                "AND tbl_name='datasets' AND sql IS NOT NULL"
            )
        ).all()
    ]
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    ddl: str = c.execute(
        text("SELECT sql FROM sqlite_master WHERE type='table' AND name='datasets'")
    ).scalar_one()
    ddl = re.sub(r'CREATE TABLE "?datasets"?', "CREATE TABLE datasets_next", ddl, count=1)
    ddl, changed = re.subn(
        r"format_type\s*=\s*'egodex'", "format_type IN ('egodex','raw_video')", ddl
    )
    if changed != 1:
        raise RuntimeError("unexpected dataset format constraint")
    op.execute(ddl)
    op.execute("INSERT INTO datasets_next SELECT * FROM datasets")
    op.execute("DROP TABLE datasets")
    op.execute("ALTER TABLE datasets_next RENAME TO datasets")
    for sql in indexes:
        op.execute(sql)
    for _, sql in triggers:
        op.execute(sql)


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of discarding raw video datasets")
