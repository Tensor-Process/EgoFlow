"""Alembic 执行环境：复用应用显式传入的连接和事务，不自行连接数据库。"""

from alembic import context
from sqlalchemy import Connection

# connection 由 initialize_storage 放入配置，必须是已开始迁移事务的应用连接。
connection = context.config.attributes.get("connection")
if not isinstance(connection, Connection):
    raise RuntimeError("run migrations through metadata init/upgrade with an explicit project root")

# 当前尚无业务 ORM 元数据，不提供 autogenerate 目标；表结构通过显式版本脚本维护。
# transactional_ddl 配合 sqlite3 显式事务模式，让建表失败与版本号修改一起回滚。
context.configure(connection=connection, target_metadata=None, transactional_ddl=True)
# 外部事务已存在时 Alembic 复用它，提交/回滚由 initialize_storage 的 engine.begin 管理。
with context.begin_transaction():
    context.run_migrations()
