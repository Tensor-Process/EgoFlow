"""新增同步视频质检的结构化 SQL 结果，不修改既有目录表。"""

from alembic import op

from egoflow.persistence.quality_v1 import TABLES, triggers

revision = "0003_video_quality"
down_revision = "0002_source_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in TABLES:
        table.create(op.get_bind())
    op.execute("CREATE INDEX ix_quality_scans_recording ON quality_scans(recording_id, status)")
    op.execute("CREATE INDEX ix_quality_samples_time ON quality_samples(scan_id, time_us)")
    op.execute(
        "CREATE INDEX ix_quality_findings_time ON quality_scan_findings(scan_id, start_frame)"
    )
    for statement in triggers():
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of deleting quality history")
