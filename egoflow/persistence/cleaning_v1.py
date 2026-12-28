"""0004 冻结 schema：固定批次、自动清洗结果和可筛选原因标签。"""

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)

from egoflow.persistence import quality_v1

metadata = MetaData()
# 复制已有定义仅用于解析外键；0004 迁移只创建下面 TABLES 中的三张新表。
# 不向历史版本的 metadata 追加表，避免改变旧迁移创建的内容。
for _table in quality_v1.metadata.sorted_tables:
    _table.to_metadata(metadata)

# 一批固定输入对应一行：保存源目录、策略版本与配置，状态只反映批次执行进度。
# total 是创建时发现的文件数，accepted/rejected/error 的计数从 items 实时聚合。
batches = Table(
    "cleaning_batches",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("root_path", String, nullable=False),
    Column("config_json", JSON, nullable=False),
    Column("config_sha256", String, nullable=False),
    Column("policy_version", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("finished_at", String),
    Column("status", String, nullable=False),
    Column("total", Integer, nullable=False),
    CheckConstraint("status IN ('queued','running','completed','interrupted')"),
    CheckConstraint("json_valid(config_json) AND total>0"),
)
# 一条 item 对应“本批中的一个输入文件”，不同批次可包含同一路径。
# pending/running 是非终态；accepted/rejected/error 是业务结果，后两者都不会进入有效集合。
items = Table(
    "cleaning_items",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("batch_id", String, ForeignKey("cleaning_batches.id"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("path", String, nullable=False),
    Column("relative_path", String, nullable=False),
    Column("adapter", String, nullable=False),
    Column("status", String, nullable=False),
    # 累计已开始的尝试次数，包含中断前的尝试；当前并不作为跨恢复的配额限制。
    Column("attempts", Integer, nullable=False),
    Column("sha256", String),
    # 指向最近一次实际扫描；接入失败或直接去重的文件可能尚未生成 scan。
    Column("scan_id", String, ForeignKey("quality_scans.id")),
    # 去重时由业务层选取同批已通过的代表，供前端说明为何排除该副本。
    Column("keeper_id", String, ForeignKey("cleaning_items.id")),
    Column("error_message", String),
    Column("elapsed_seconds", Float),
    Column("started_at", String),
    Column("finished_at", String),
    CheckConstraint("status IN ('pending','running','accepted','rejected','error')"),
    CheckConstraint("attempts>=0 AND position>=0"),
    UniqueConstraint("batch_id", "position"),
    UniqueConstraint("batch_id", "path"),
)
# 一条 item 可有多个原因，如同时持续黑屏与低清晰度；复合主键阻止重复标签。
# 这里只保存稳定原因码，中文标签由 operators.cleaning.REASON_LABELS 提供。
reasons = Table(
    "cleaning_reasons",
    metadata,
    Column("item_id", String, ForeignKey("cleaning_items.id"), primary_key=True, nullable=False),
    Column("code", String, primary_key=True, nullable=False),
)
# 分别支持待处理队列领取、批内哈希去重和前端按原因筛选。
Index("ix_cleaning_items_queue", items.c.batch_id, items.c.status, items.c.position)
Index("ix_cleaning_items_hash", items.c.batch_id, items.c.sha256, items.c.status)
Index("ix_cleaning_reasons_code", reasons.c.code, reasons.c.item_id)
TABLES = (batches, items, reasons)
