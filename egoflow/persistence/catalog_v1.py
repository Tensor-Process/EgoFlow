"""目录 schema v1 的冻结定义，同时供 0002 迁移与 SQLAlchemy Core 查询使用。

后续结构变化必须新增迁移与新版定义，不能回写本文件改变历史迁移。
契约仍以 connectors/datasets 的 Python 类型为准；此处只描述持久化字段。
"""

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)

metadata = MetaData()


def text(name: str, *, nullable: bool = False, primary: bool = False) -> Column[str]:
    """声明非空文本列；主键显式 NOT NULL，避免 SQLite 非整数主键的空值例外。"""
    return Column(name, String, nullable=nullable, primary_key=primary)


def identity() -> list[Column[str]]:
    """所有实体采用契约 UUID 字符串及 UTC 创建时间。"""
    return [text("id", primary=True), text("created_at")]


def json_checks(*columns: str) -> list[CheckConstraint]:
    """JSON 的深层语义由契约验证；数据库至少拒绝非法 JSON。"""
    return [CheckConstraint(f"json_valid({column})") for column in columns]


assets = Table(
    "assets",
    metadata,
    *identity(),
    text("uri"),
    text("media_type"),
    text("sha256"),
    Column("size_bytes", Integer, nullable=False),
    Column("managed", Integer, nullable=False),
    Column("license_json", JSON, nullable=False),
    text("storage_kind"),
    text("availability"),
    text("updated_at"),
    text("last_verified_at", nullable=True),
    CheckConstraint("typeof(size_bytes)='integer' AND size_bytes>=0"),
    CheckConstraint("managed IN (0,1)"),
    CheckConstraint("storage_kind='local'"),
    CheckConstraint("availability IN ('available','missing','changed')"),
    CheckConstraint("length(sha256)=64 AND sha256 NOT GLOB '*[^0-9a-f]*'"),
    *json_checks("license_json"),
)
Index("ix_assets_sha256", assets.c.sha256)
Index("ix_assets_uri", assets.c.uri)

sources = Table(
    "sources",
    metadata,
    *identity(),
    text("name"),
    text("kind"),
    text("adapter_name"),
    text("origin_uri"),
    text("external_dataset_id", nullable=True),
    Column("extensions_json", JSON, nullable=False),
    text("created_by"),
    text("updated_at"),
    CheckConstraint("kind IN ('raw_video','structured_dataset')"),
    CheckConstraint("length(name)>0 AND length(adapter_name)>0"),
    *json_checks("extensions_json"),
)

source_revisions = Table(
    "source_revisions",
    metadata,
    *identity(),
    Column("source_id", String, ForeignKey("sources.id", ondelete="RESTRICT"), nullable=False),
    Column("revision_no", Integer, nullable=False),
    text("schema_version"),
    text("upstream_revision", nullable=True),
    text("fingerprint"),
    text("status"),
    Column("source_snapshot_json", JSON, nullable=False),
    Column("spec_json", JSON, nullable=False),
    Column("components_json", JSON, nullable=False),
    Column("mapping_json", JSON, nullable=False),
    Column("capabilities_json", JSON, nullable=False),
    Column("issues_json", JSON, nullable=False),
    Column("manifest_asset_id", String, ForeignKey("assets.id", ondelete="RESTRICT")),
    Column("validation_report_asset_id", String, ForeignKey("assets.id", ondelete="RESTRICT")),
    text("manifest_sha256", nullable=True),
    text("published_at", nullable=True),
    text("created_by"),
    UniqueConstraint("source_id", "revision_no"),
    UniqueConstraint("source_id", "fingerprint"),
    CheckConstraint("typeof(revision_no)='integer' AND revision_no>=1"),
    CheckConstraint("status IN ('building','validated','published','failed')"),
    CheckConstraint("(status='published') = (published_at IS NOT NULL)"),
    CheckConstraint("length(fingerprint)=64 AND fingerprint NOT GLOB '*[^0-9a-f]*'"),
    CheckConstraint("length(created_by)>0"),
    CheckConstraint(
        "manifest_sha256 IS NULL OR (length(manifest_sha256)=64 "
        "AND manifest_sha256 NOT GLOB '*[^0-9a-f]*')"
    ),
    CheckConstraint(
        "status NOT IN ('validated','published') OR (manifest_asset_id IS NOT NULL "
        "AND validation_report_asset_id IS NOT NULL AND manifest_sha256 IS NOT NULL "
        "AND manifest_asset_id<>validation_report_asset_id)"
    ),
    *json_checks(
        "source_snapshot_json",
        "spec_json",
        "components_json",
        "mapping_json",
        "capabilities_json",
        "issues_json",
    ),
)

source_revision_assets = Table(
    "source_revision_assets",
    metadata,
    Column(
        "source_revision_id",
        String,
        ForeignKey("source_revisions.id", ondelete="RESTRICT"),
        nullable=False,
        primary_key=True,
    ),
    Column(
        "asset_id",
        String,
        ForeignKey("assets.id", ondelete="RESTRICT"),
        nullable=False,
        primary_key=True,
    ),
    Column("position", Integer, nullable=False),
    Column("asset_position", Integer, nullable=False),
    text("created_at"),
    Column("roles_json", JSON, nullable=False),
    Column("native_paths_json", JSON, nullable=False),
    # 资产可跨版本复用；保留当次清单的路径/创建时间，不让资产定位变化重写旧清单。
    Column("asset_snapshot_json", JSON, nullable=False),
    UniqueConstraint("source_revision_id", "position"),
    CheckConstraint("position>=0"),
    UniqueConstraint("source_revision_id", "asset_position"),
    CheckConstraint("asset_position>=0"),
    *json_checks("roles_json", "native_paths_json", "asset_snapshot_json"),
    CheckConstraint("json_array_length(roles_json)>0 AND json_array_length(native_paths_json)>0"),
)

recordings = Table(
    "recordings",
    metadata,
    *identity(),
    text("source_revision_id"),
    text("native_id"),
    text("name"),
    text("primary_video_asset_id"),
    Column("position", Integer, nullable=False),
    Column("duration_us", Integer),
    Column("timeline_json", JSON, nullable=False),
    text("original_split", nullable=True),
    Column("extensions_json", JSON, nullable=False),
    UniqueConstraint("source_revision_id", "native_id"),
    UniqueConstraint("source_revision_id", "position"),
    UniqueConstraint("id", "source_revision_id"),
    ForeignKeyConstraint(
        ["source_revision_id", "primary_video_asset_id"],
        ["source_revision_assets.source_revision_id", "source_revision_assets.asset_id"],
        ondelete="RESTRICT",
    ),
    CheckConstraint("position>=0"),
    CheckConstraint("duration_us IS NULL OR (typeof(duration_us)='integer' AND duration_us>0)"),
    CheckConstraint("json_extract(timeline_json,'$.basis') IN ('pts','derived','unknown')"),
    *json_checks("timeline_json", "extensions_json"),
)

episodes = Table(
    "episodes",
    metadata,
    *identity(),
    text("source_revision_id"),
    text("recording_id"),
    text("native_id"),
    Column("position", Integer, nullable=False),
    Column("start_us", Integer, nullable=False),
    Column("end_us", Integer, nullable=False),
    text("origin"),
    text("original_split", nullable=True),
    Column("extensions_json", JSON, nullable=False),
    ForeignKeyConstraint(
        ["recording_id", "source_revision_id"],
        ["recordings.id", "recordings.source_revision_id"],
        ondelete="RESTRICT",
    ),
    UniqueConstraint("recording_id", "native_id"),
    UniqueConstraint("source_revision_id", "position"),
    CheckConstraint(
        "position>=0 AND typeof(start_us)='integer' AND typeof(end_us)='integer' "
        "AND start_us>=0 AND end_us>start_us"
    ),
    CheckConstraint("origin IN ('source','human')"),
    *json_checks("extensions_json"),
)

streams = Table(
    "streams",
    metadata,
    *identity(),
    text("source_revision_id"),
    text("recording_id"),
    text("asset_id"),
    text("name"),
    text("modality"),
    Column("position", Integer, nullable=False),
    Column("sample_count", Integer),
    Column("locator_json", JSON, nullable=False),
    Column("time_json", JSON, nullable=False),
    Column("semantics_json", JSON, nullable=False),
    Column("field_schema_json", JSON, nullable=False),
    ForeignKeyConstraint(
        ["recording_id", "source_revision_id"],
        ["recordings.id", "recordings.source_revision_id"],
        ondelete="RESTRICT",
    ),
    ForeignKeyConstraint(
        ["source_revision_id", "asset_id"],
        ["source_revision_assets.source_revision_id", "source_revision_assets.asset_id"],
        ondelete="RESTRICT",
    ),
    UniqueConstraint("recording_id", "name"),
    UniqueConstraint("source_revision_id", "position"),
    CheckConstraint("position>=0"),
    CheckConstraint("sample_count IS NULL OR (typeof(sample_count)='integer' AND sample_count>=0)"),
    CheckConstraint("modality IN ('rgb','camera_pose','wrist_pose')"),
    CheckConstraint("(modality='rgb') = (json_extract(locator_json,'$.kind')='video')"),
    *json_checks("locator_json", "time_json", "semantics_json", "field_schema_json"),
)
Index("ix_streams_recording_modality", streams.c.recording_id, streams.c.modality)


def triggers() -> list[str]:
    """返回封存及跨表范围保护的冻结 DDL；更新归属时同时检查 OLD 和 NEW。"""
    result = [
        "CREATE TRIGGER source_revision_initial BEFORE INSERT ON source_revisions "
        "WHEN NEW.status<>'building' BEGIN SELECT RAISE(ABORT,'revision must start building'); END",
        "CREATE TRIGGER source_revision_delete BEFORE DELETE ON source_revisions "
        "WHEN OLD.status<>'building' BEGIN SELECT RAISE(ABORT,'sealed revision'); END",
    ]
    immutable = [
        column.name
        for column in source_revisions.columns
        if column.name not in ("status", "published_at")
    ]
    changed = " OR ".join(f"NEW.{name} IS NOT OLD.{name}" for name in immutable)
    result.append(
        "CREATE TRIGGER source_revision_transition BEFORE UPDATE ON source_revisions BEGIN "
        "SELECT CASE WHEN NOT ((OLD.status='building' "
        "AND NEW.status IN ('building','validated','failed')) "
        "OR (OLD.status='validated' AND NEW.status IN ('published','failed'))) "
        "THEN RAISE(ABORT,'invalid revision transition') END; "
        f"SELECT CASE WHEN OLD.status='validated' AND ({changed}) "
        "THEN RAISE(ABORT,'validated content is immutable') END; END"
    )
    for table in (source_revision_assets, recordings, episodes, streams):
        for operation, prefixes in (
            ("INSERT", ("NEW",)),
            ("DELETE", ("OLD",)),
            ("UPDATE", ("OLD", "NEW")),
        ):
            checks = " ".join(
                "SELECT CASE WHEN (SELECT status FROM source_revisions WHERE id="
                f"{prefix}.source_revision_id)<>'building' "
                "THEN RAISE(ABORT,'sealed source children') END;"
                for prefix in prefixes
            )
            result.append(
                f"CREATE TRIGGER {table.name}_{operation.lower()}_seal BEFORE "
                f"{operation} ON {table.name} BEGIN {checks} END"
            )
    identity_columns = (
        "id",
        "created_at",
        "sha256",
        "size_bytes",
        "media_type",
        "managed",
        "storage_kind",
        "license_json",
    )
    changes = " OR ".join(f"NEW.{key} IS NOT OLD.{key}" for key in identity_columns)
    result.append(
        "CREATE TRIGGER asset_identity BEFORE UPDATE ON assets WHEN "
        + changes
        + " BEGIN SELECT RAISE(ABORT,'immutable asset identity'); END"
    )
    for operation in ("INSERT", "UPDATE"):
        result.append(
            f"CREATE TRIGGER episode_range_{operation.lower()} BEFORE {operation} ON episodes "
            "WHEN NOT EXISTS (SELECT 1 FROM recordings r WHERE r.id=NEW.recording_id "
            "AND r.source_revision_id=NEW.source_revision_id AND r.duration_us IS NOT NULL "
            "AND NEW.end_us<=r.duration_us "
            "AND (r.original_split IS NULL OR NEW.original_split IS NULL "
            "OR r.original_split=NEW.original_split)) "
            "BEGIN SELECT RAISE(ABORT,'episode range or split mismatch'); END"
        )
    result.append(
        "CREATE TRIGGER source_revision_seal_check BEFORE UPDATE OF status ON source_revisions "
        "WHEN NEW.status='validated' BEGIN "
        "SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM recordings WHERE source_revision_id=NEW.id) "
        "THEN RAISE(ABORT,'source requires recordings') END; "
        "SELECT CASE WHEN EXISTS(SELECT 1 FROM recordings r WHERE r.source_revision_id=NEW.id "
        "AND NOT EXISTS(SELECT 1 FROM streams s WHERE s.recording_id=r.id AND s.modality='rgb' "
        "AND s.asset_id=r.primary_video_asset_id)) THEN RAISE(ABORT,'primary RGB missing') END; END"
    )
    return result
