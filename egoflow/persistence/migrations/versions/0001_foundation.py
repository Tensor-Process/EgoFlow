"""建立迁移历史基线；业务表在后续经过评审的迁移中逐步增加。"""

# 当前迁移的稳定标识，成功升级后由 Alembic 写入 alembic_version。
revision = "0001_foundation"
# 首个迁移没有前置版本；后续迁移在此填写直接父 revision。
down_revision = None
# 当前无分支标签，也无额外的跨分支迁移依赖。
branch_labels = None
depends_on = None


def upgrade() -> None:
    """声明初始版本，不建业务表；版本表与版本号由 Alembic 自身管理。"""
    pass


def downgrade() -> None:
    """拒绝自动降级；回退需要恢复一致性备份及与备份匹配的代码版本。"""
    raise RuntimeError("automatic downgrade is unsupported; restore a verified backup instead")
