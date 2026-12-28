"""0008 frozen schema for calibration, remote inference and motion eligibility."""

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
    text,
)

from egoflow.persistence import catalog_v1, cleaning_v1

metadata = MetaData()
for _table in (*catalog_v1.metadata.sorted_tables, *cleaning_v1.metadata.sorted_tables):
    if _table.name not in metadata.tables:
        _table.to_metadata(metadata)

calibrations = Table(
    "camera_calibrations",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("schema_version", String, nullable=False),
    Column("camera_model", String, nullable=False),
    Column("image_width", Integer, nullable=False),
    Column("image_height", Integer, nullable=False),
    Column("parameters_json", JSON, nullable=False),
    Column("content_sha256", String, nullable=False),
    Column("asset_id", String, ForeignKey("assets.id"), nullable=False),
    Column("source_kind", String, nullable=False),
    Column("verification_state", String, nullable=False),
    Column("evidence", String, nullable=False),
    Column("created_at", String, nullable=False),
    CheckConstraint("image_width>0 AND image_height>0 AND json_valid(parameters_json)"),
    CheckConstraint("verification_state IN ('declared','verified','estimated')"),
    CheckConstraint("source_kind IN ('source','user','derived')"),
)
bindings = Table(
    "video_calibration_bindings",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("video_stream_id", String, ForeignKey("streams.id"), nullable=False),
    Column("calibration_id", String, ForeignKey("camera_calibrations.id"), nullable=False),
    Column("evidence", String, nullable=False),
    Column("supersedes_id", String, ForeignKey("video_calibration_bindings.id"), unique=True),
    Column("created_at", String, nullable=False),
)
Index(
    "ux_calibration_initial",
    bindings.c.video_stream_id,
    unique=True,
    sqlite_where=text("supersedes_id IS NULL"),
)
annotations = Table(
    "hand_pose_annotations",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("batch_id", String, ForeignKey("cleaning_batches.id"), nullable=False),
    Column("item_id", String, ForeignKey("cleaning_items.id"), nullable=False),
    Column("source_revision_id", String, ForeignKey("source_revisions.id"), nullable=False),
    Column("video_stream_id", String, ForeignKey("streams.id"), nullable=False),
    Column("video_sha256", String, nullable=False),
    Column("calibration_id", String, ForeignKey("camera_calibrations.id"), nullable=False),
    Column("intrinsics_sha256", String, nullable=False),
    Column("endpoint", String, nullable=False),
    Column("request_sha256", String, nullable=False),
    Column("config_json", JSON, nullable=False),
    Column("remote_job_id", String),
    Column("status", String, nullable=False),
    Column("raw_zip_asset_id", String, ForeignKey("assets.id")),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Column("error_code", String),
    CheckConstraint("json_valid(config_json)"),
    CheckConstraint(
        "status IN ('submitting','remote','downloaded','succeeded','failed','unknown')"
    ),
    CheckConstraint(
        "status NOT IN ('remote','downloaded','succeeded') OR remote_job_id IS NOT NULL"
    ),
    CheckConstraint("status NOT IN ('downloaded','succeeded') OR raw_zip_asset_id IS NOT NULL"),
)
Index(
    "ux_hand_active",
    annotations.c.item_id,
    annotations.c.request_sha256,
    unique=True,
    sqlite_where=text("status<>'failed'"),
)
normalizations = Table(
    "hand_pose_normalizations",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("annotation_id", String, ForeignKey("hand_pose_annotations.id"), nullable=False),
    Column("parser_version", String, nullable=False),
    Column("artifact_id", String, ForeignKey("assets.id"), nullable=False),
    Column("metadata_json", JSON, nullable=False),
    Column("created_at", String, nullable=False),
    UniqueConstraint("annotation_id", "parser_version"),
    CheckConstraint("json_valid(metadata_json)"),
)
evaluations = Table(
    "motion_eligibility_evaluations",
    metadata,
    Column("id", String, primary_key=True, nullable=False),
    Column("normalization_id", String, ForeignKey("hand_pose_normalizations.id"), nullable=False),
    Column("policy_sha256", String, nullable=False),
    Column("policy_json", JSON, nullable=False),
    Column("artifact_id", String, ForeignKey("assets.id"), nullable=False),
    Column("usability", String, nullable=False),
    Column("left_valid_fraction", Float, nullable=False),
    Column("right_valid_fraction", Float, nullable=False),
    Column("windows_json", JSON, nullable=False),
    Column("reasons_json", JSON, nullable=False),
    Column("created_at", String, nullable=False),
    UniqueConstraint("normalization_id", "policy_sha256"),
    CheckConstraint("usability IN ('usable','partial','unusable')"),
    CheckConstraint("left_valid_fraction BETWEEN 0 AND 1 AND right_valid_fraction BETWEEN 0 AND 1"),
    CheckConstraint(
        "json_valid(policy_json) AND json_valid(windows_json) AND json_valid(reasons_json)"
    ),
)
TABLES = (calibrations, bindings, annotations, normalizations, evaluations)
