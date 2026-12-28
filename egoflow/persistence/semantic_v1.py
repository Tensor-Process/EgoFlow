"""0006 冻结 schema：机器语义标注及可查询动作；图片和密钥不入库。"""

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    text,
)

from egoflow.persistence import cleaning_v1

metadata = MetaData()
for _table in cleaning_v1.metadata.sorted_tables:
    _table.to_metadata(metadata)

annotations = Table(
    "semantic_annotations",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("batch_id", String, ForeignKey("cleaning_batches.id"), nullable=False),
    Column("item_id", String, ForeignKey("cleaning_items.id"), nullable=False),
    Column("source_revision_id", String, ForeignKey("source_revisions.id"), nullable=False),
    Column("recording_id", String, ForeignKey("recordings.id"), nullable=False),
    Column("video_stream_id", String, ForeignKey("streams.id"), nullable=False),
    Column("video_sha256", String, nullable=False),
    Column("operator_version", String, nullable=False),
    Column("prompt_version", String, nullable=False),
    Column("config_sha256", String, nullable=False),
    Column("config_json", JSON, nullable=False),
    Column("request_sha256", String, nullable=False),
    Column("evidence_json", JSON, nullable=False),
    Column("requested_model", String, nullable=False),
    Column("response_model", String),
    Column("response_id", String),
    Column("usage_json", JSON),
    Column("summary", String),
    Column("uncertainty", String),
    Column("status", String, nullable=False),
    Column("created_at", String, nullable=False),
    Column("finished_at", String),
    Column("error_code", String),
    Column("error_message", String),
    CheckConstraint("status IN ('running','succeeded','failed')"),
    CheckConstraint("json_valid(config_json) AND json_valid(evidence_json)"),
    CheckConstraint("status='running' OR finished_at IS NOT NULL"),
    CheckConstraint(
        "status<>'succeeded' OR (summary IS NOT NULL AND uncertainty IS NOT NULL "
        "AND response_id IS NOT NULL AND response_model IS NOT NULL)"
    ),
    CheckConstraint("status<>'failed' OR error_code IS NOT NULL"),
)
actions = Table(
    "semantic_actions",
    metadata,
    Column(
        "annotation_id",
        String,
        ForeignKey("semantic_annotations.id"),
        primary_key=True,
        nullable=False,
    ),
    Column("position", Integer, primary_key=True, nullable=False),
    Column("verb", String, nullable=False),
    Column("objects_json", JSON, nullable=False),
    Column("description", String, nullable=False),
    CheckConstraint("position>=0 AND length(verb)>0 AND json_valid(objects_json)"),
)
# 同一固定成员和配置只允许一个在途/成功结果，失败重试保留旧历史。
Index(
    "ux_semantic_active",
    annotations.c.item_id,
    annotations.c.config_sha256,
    unique=True,
    sqlite_where=text("status IN ('running','succeeded')"),
)
Index("ix_semantic_batch", annotations.c.batch_id, annotations.c.created_at, annotations.c.id)
Index("ix_semantic_verb", actions.c.verb, actions.c.annotation_id)
TABLES = (annotations, actions)
