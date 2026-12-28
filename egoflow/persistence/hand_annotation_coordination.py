"""Read the local task reservation shared with legacy hand executors."""

from sqlalchemy import text

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.persistence.sqlite import metadata_engine


def active_hand_task_id(settings: LocalStorageConfig) -> str | None:
    """Read the task reserving the hand executor while the caller holds its lock."""
    engine = metadata_engine(settings)
    try:
        with engine.connect() as c:
            return c.execute(
                text("SELECT id FROM hand_annotation_tasks WHERE status='running'")
            ).scalar_one_or_none()
    finally:
        engine.dispose()
