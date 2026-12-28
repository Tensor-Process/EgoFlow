"""0003 冻结 schema：同步单视频扫描及可查询指标；不是 P04 作业/租约系统。"""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
)

from egoflow.persistence import catalog_v1

metadata = MetaData()
# 仅复制外键目标，不向历史目录 metadata 添加表。
for _table in catalog_v1.metadata.sorted_tables:
    _table.to_metadata(metadata)


def text(name: str, *, nullable: bool = False, primary: bool = False) -> Column[str]:
    return Column(name, String, nullable=nullable, primary_key=primary)


# 扫描身份和执行状态；输入/配置在创建后冻结，区别于各项质量 check 的状态。
scans = Table(
    "quality_scans",
    metadata,
    text("id", primary=True),
    Column("source_revision_id", String, ForeignKey("source_revisions.id"), nullable=False),
    Column("recording_id", String, ForeignKey("recordings.id"), nullable=False),
    Column("stream_id", String, ForeignKey("streams.id"), nullable=False),
    text("operator_version"),
    text("config_sha256"),
    Column("config_json", JSON, nullable=False),
    text("status"),
    text("created_at"),
    text("finished_at", nullable=True),
    text("error_code", nullable=True),
    text("error_message", nullable=True),
    Column("processed_frames", Integer, nullable=False),
    CheckConstraint("status IN ('running','succeeded','failed')"),
    CheckConstraint("processed_frames>=0"),
    CheckConstraint("json_valid(config_json)"),
    CheckConstraint(
        "(status='running' AND finished_at IS NULL) OR "
        "(status<>'running' AND finished_at IS NOT NULL)"
    ),
    CheckConstraint(
        "(status='failed' AND error_code IS NOT NULL) OR (status<>'failed' AND error_code IS NULL)"
    ),
)
# 每帧标量供曲线与游标分页；不在数据库保存 RGB 像素或一个巨大的结果 JSON。
samples = Table(
    "quality_samples",
    metadata,
    Column("scan_id", String, ForeignKey("quality_scans.id"), primary_key=True, nullable=False),
    Column("frame_index", Integer, primary_key=True, nullable=False),
    Column("native_pts", Integer),
    Column("time_us", Integer),
    Column("duration_us", Integer),
    Column("corrupt", Boolean, nullable=False),
    Column("pts_delta_us", Float),
    Column("dark_ratio", Float, nullable=False),
    Column("sharpness", Float),
    Column("black", Boolean, nullable=False),
    Column("blurry", Boolean),
    CheckConstraint("frame_index>=0"),
    CheckConstraint("dark_ratio BETWEEN 0 AND 1"),
    CheckConstraint("duration_us IS NULL OR duration_us>0"),
    CheckConstraint("sharpness IS NULL OR sharpness>=0"),
)
# 每个算子的最终判定；仅完整扫描成功发布时写入。
checks = Table(
    "quality_scan_checks",
    metadata,
    Column("scan_id", String, ForeignKey("quality_scans.id"), primary_key=True, nullable=False),
    text("operator", primary=True),
    text("status"),
    text("reason", nullable=True),
    CheckConstraint("status IN ('pass','fail','indeterminate','not_applicable')"),
)
# 汇总值拆成可查询的数值行，便于 SQL 排序/筛选；未知值可为 NULL。
metrics = Table(
    "quality_metrics",
    metadata,
    Column("scan_id", String, ForeignKey("quality_scans.id"), primary_key=True, nullable=False),
    text("operator", primary=True),
    text("metric", primary=True),
    Column("value", Float),
)
# 合并后的异常帧区间；两端时间要么同时有效，要么同时未知。
findings = Table(
    "quality_scan_findings",
    metadata,
    text("id", primary=True),
    Column("scan_id", String, ForeignKey("quality_scans.id"), nullable=False),
    text("reason"),
    Column("start_frame", Integer, nullable=False),
    Column("end_frame", Integer, nullable=False),
    Column("start_us", Integer),
    Column("end_us", Integer),
    CheckConstraint("0<=start_frame AND start_frame<end_frame"),
    CheckConstraint(
        "(start_us IS NULL AND end_us IS NULL) OR "
        "(start_us IS NOT NULL AND end_us IS NOT NULL AND 0<=start_us AND start_us<end_us)"
    ),
)
TABLES = (scans, samples, checks, metrics, findings)


def triggers() -> list[str]:
    """生成数据库层保护，防止绕过 Repository 的 SQL 写入破坏输入/结果约束。

    创建时验证来源、Recording、RGB Stream 属于同一已发布版本；
    扫描终态不可修改，结果表只允许在 running 期间追加，不能覆盖历史行。
    """
    statements = [
        """CREATE TRIGGER quality_scan_scope BEFORE INSERT ON quality_scans BEGIN
        SELECT CASE WHEN NOT EXISTS (
          SELECT 1 FROM streams s JOIN recordings r ON r.id=s.recording_id
          JOIN source_revisions v ON v.id=r.source_revision_id
          WHERE s.id=NEW.stream_id AND r.id=NEW.recording_id
          AND r.source_revision_id=NEW.source_revision_id AND s.modality='rgb'
          AND v.status='published'
        ) THEN RAISE(ABORT,'quality scope mismatch') END;
        SELECT CASE WHEN NEW.status<>'running' THEN RAISE(ABORT,'scan must start running') END;
        END""",
        """CREATE TRIGGER quality_scan_frozen BEFORE UPDATE ON quality_scans
        WHEN OLD.status<>'running' OR NEW.id<>OLD.id
        OR NEW.source_revision_id<>OLD.source_revision_id OR NEW.recording_id<>OLD.recording_id
        OR NEW.stream_id<>OLD.stream_id OR NEW.config_json<>OLD.config_json
        OR NEW.config_sha256<>OLD.config_sha256 OR NEW.operator_version<>OLD.operator_version
        OR NEW.created_at<>OLD.created_at OR NEW.processed_frames<OLD.processed_frames
        BEGIN SELECT RAISE(ABORT,'scan input or terminal result is immutable'); END""",
        """CREATE TRIGGER quality_scan_no_delete BEFORE DELETE ON quality_scans
        BEGIN SELECT RAISE(ABORT,'scan history is immutable'); END""",
    ]
    # TABLES[0] 是扫描本身；其余表均通过 scan_id 绑定同一次执行。
    # 即使有人直接执行 SQL，也不能在终态扫描上继续塞入结果。
    for table in TABLES[1:]:
        statements.append(f"""CREATE TRIGGER {table.name}_running BEFORE INSERT ON {table.name}
        WHEN NOT EXISTS (SELECT 1 FROM quality_scans WHERE id=NEW.scan_id AND status='running')
        BEGIN SELECT RAISE(ABORT,'scan is not running'); END""")
        for action in ("UPDATE", "DELETE"):
            statements.append(f"""CREATE TRIGGER {table.name}_{action.lower()}
            BEFORE {action} ON {table.name}
            BEGIN SELECT RAISE(ABORT,'quality rows are append only'); END""")
    return statements
