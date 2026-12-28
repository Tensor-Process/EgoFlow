"""新增首批七张来源目录表；catalog_v1 是冻结的历史 schema，后续禁止回写。"""

from alembic import op

from egoflow.persistence.catalog_v1 import metadata, triggers

revision = "0002_source_catalog"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """按外键顺序创建明确版本的表，再创建不可变与范围校验触发器。"""
    for table in metadata.sorted_tables:
        table.create(op.get_bind())
    for statement in triggers():
        op.execute(statement)


def downgrade() -> None:
    """含来源内容的库不自动删表回退，应使用经过验证的备份恢复。"""
    raise RuntimeError("restore a verified backup instead of dropping the source catalog")
