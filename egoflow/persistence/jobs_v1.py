"""0007 workflow job schema. Tasks own attempts; effects are opaque result references."""

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
)

metadata = MetaData()
jobs = Table(
    "pipeline_jobs",
    metadata,
    Column("id", String, primary_key=True),
    Column("definition_sha256", String, nullable=False, unique=True),
    Column("scope_id", String, nullable=False),
    Column("label", String, nullable=False),
    Column("definition_json", JSON, nullable=False),
    Column("status", String, nullable=False),
    Column("total", Integer, nullable=False),
    Column("pause_requested", Boolean, nullable=False, default=False),
    Column("last_error_code", String),
    Column("created_at", String, nullable=False),
    Column("started_at", String),
    Column("finished_at", String),
    CheckConstraint("status IN ('queued','running','paused','completed')"),
    CheckConstraint("total>0 AND json_valid(definition_json)"),
)
tasks = Table(
    "pipeline_tasks",
    metadata,
    Column("id", String, primary_key=True),
    Column("job_id", String, ForeignKey("pipeline_jobs.id"), nullable=False),
    Column("position", Integer, nullable=False),
    Column("inputs_json", JSON, nullable=False),
    Column("status", String, nullable=False),
    Column("attempt_id", String),
    Column("cached", Boolean, nullable=False, default=False),
    Column("outputs_json", JSON),
    Column("error_code", String),
    UniqueConstraint("job_id", "position"),
    CheckConstraint("position>=0 AND json_valid(inputs_json)"),
    CheckConstraint("status IN ('pending','running','succeeded','failed','unknown')"),
)
attempts = Table(
    "pipeline_task_attempts",
    metadata,
    Column("id", String, primary_key=True),
    Column("task_id", String, ForeignKey("pipeline_tasks.id"), nullable=False),
    Column("status", String, nullable=False),
    Column("effect_ref", String),
    Column("effect_status", String, nullable=False, default="none"),
    Column("cached", Boolean, nullable=False, default=False),
    Column("usage_json", JSON),
    Column("result_json", JSON),
    Column("error_code", String),
    Column("created_at", String, nullable=False),
    Column("finished_at", String),
    CheckConstraint("status IN ('running','succeeded','failed','unknown')"),
    CheckConstraint("effect_status IN ('none','submitted','succeeded','failed','unknown')"),
)
Index("ix_pipeline_scope", jobs.c.scope_id, jobs.c.created_at)
Index("ix_pipeline_pending", tasks.c.job_id, tasks.c.status, tasks.c.position)
Index("ix_pipeline_effect", attempts.c.effect_ref)
TABLES = (jobs, tasks, attempts)
