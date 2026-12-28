"""Dataset-wide deletion policy and cleanup of owned records."""

from sqlalchemy import Connection, text

from egoflow.datasets.preview_contracts import GalleryError

# The list and the atomic DELETE use the same dataset-wide exclusion rule.
BUSY_DATASETS = """
    SELECT DISTINCT dataset_id FROM dataset_versions
    WHERE publication_state='building' OR id IN (
        SELECT input_version_id FROM cleaning_tasks WHERE status IN ('running','paused')
        UNION ALL
        SELECT version_id FROM hand_annotation_tasks WHERE status IN ('running','paused')
        UNION ALL
        SELECT dt.input_version_id FROM semantic_caption_dataset_tasks dt
        JOIN semantic_caption_tasks t ON t.id=dt.task_id WHERE t.status IN ('running','paused')
    )
"""
BUSY_REASON = "请先结束该数据集的导入、清洗或标注任务"
_VERSIONS = "SELECT id FROM dataset_versions WHERE dataset_id=:id"


def delete_dataset(c: Connection, dataset_id: str) -> None:
    # Remove the parent first. Only this transaction sees it missing, so only
    # its children can be unsealed. All FKs are checked again at commit.
    c.exec_driver_sql("PRAGMA defer_foreign_keys=ON")
    _delete_parent(c, dataset_id)
    for table in ("training_exports", "action_splits", "action_samples"):
        c.execute(text(f"DELETE FROM {table} WHERE dataset_id=:id"), {"id": dataset_id})
    for table in ("semantic_result_evidence", "semantic_sample_results"):
        c.execute(
            text(f"""DELETE FROM {table} WHERE task_id IN
            (SELECT task_id FROM dataset_task_outputs WHERE dataset_id=:id)"""),
            {"id": dataset_id},
        )
    for table in ("segment_set_members", "segment_set_revisions", "segment_revisions"):
        c.execute(
            text(f"""DELETE FROM {table} WHERE scope_id IN
            (SELECT id FROM annotation_scopes WHERE dataset_id=:id)"""),
            {"id": dataset_id},
        )
    for table in (
        "annotation_edit_receipts",
        "annotation_scopes",
        "dataset_task_outputs",
        "dataset_merge_plans",
        "dataset_releases",
        "dataset_branches",
        "dataset_snapshot_items",
        "dataset_snapshot_parents",
        "dataset_snapshots",
        "annotation_revisions",
    ):
        c.execute(text(f"DELETE FROM {table} WHERE dataset_id=:id"), {"id": dataset_id})
    _delete_hand_tasks(c, dataset_id)
    _delete_caption_tasks(c, dataset_id)
    _delete_cleaning_tasks(c, dataset_id)
    c.execute(
        text(f"DELETE FROM dataset_version_items WHERE dataset_version_id IN ({_VERSIONS})"),
        {"id": dataset_id},
    )
    c.execute(text("DELETE FROM dataset_versions WHERE dataset_id=:id"), {"id": dataset_id})


def _delete_parent(c: Connection, dataset_id: str) -> None:
    # The first write acquires SQLite's writer lock before checking task ownership.
    params = {"id": dataset_id}
    deleted = c.execute(
        text(f"""DELETE FROM datasets WHERE id=:id AND deleted_at IS NULL
                 AND id NOT IN ({BUSY_DATASETS}) RETURNING id"""),
        params,
    ).first()
    if deleted:
        return
    if c.scalar(text("SELECT 1 FROM datasets WHERE id=:id AND deleted_at IS NULL"), params):
        raise GalleryError("DATASET_BUSY", BUSY_REASON)
    raise GalleryError("DATASET_NOT_FOUND", "数据集不存在或已删除")


def _delete_hand_tasks(c: Connection, dataset_id: str) -> None:
    tasks = f"SELECT id FROM hand_annotation_tasks WHERE version_id IN ({_VERSIONS})"
    for table in ("hand_annotation_task_inputs", "hand_annotation_task_runs"):
        c.execute(text(f"DELETE FROM {table} WHERE task_id IN ({tasks})"), {"id": dataset_id})
    c.execute(text(f"DELETE FROM hand_annotation_tasks WHERE id IN ({tasks})"), {"id": dataset_id})


def _delete_caption_tasks(c: Connection, dataset_id: str) -> None:
    tasks = f"""SELECT task_id FROM semantic_caption_dataset_tasks
                WHERE input_version_id IN ({_VERSIONS})"""
    params = {"id": dataset_id}
    for table in (
        "semantic_caption_windows",
        "semantic_caption_runs",
        "semantic_caption_samples",
        "semantic_caption_clips",
    ):
        c.execute(text(f"DELETE FROM {table} WHERE task_id IN ({tasks})"), params)
    # Keep the dataset link until the task guard has verified its version.
    c.execute(text(f"DELETE FROM semantic_caption_tasks WHERE id IN ({tasks})"), params)
    c.execute(
        text(f"DELETE FROM semantic_caption_dataset_tasks WHERE task_id IN ({tasks})"), params
    )


def _delete_cleaning_tasks(c: Connection, dataset_id: str) -> None:
    tasks = f"SELECT id FROM cleaning_tasks WHERE input_version_id IN ({_VERSIONS})"
    # Independent batch consumers keep their inputs and decisions.
    batches = f"""SELECT t.batch_id FROM cleaning_tasks t WHERE t.id IN ({tasks})
        AND NOT EXISTS (SELECT 1 FROM pipeline_jobs WHERE scope_id=t.batch_id)
        AND NOT EXISTS (SELECT 1 FROM semantic_annotations WHERE batch_id=t.batch_id)
        AND NOT EXISTS (SELECT 1 FROM hand_pose_annotations WHERE batch_id=t.batch_id)
        AND NOT EXISTS (SELECT 1 FROM semantic_caption_tasks
                        WHERE json_extract(definition_json,'$.batch_id')=t.batch_id)"""
    params = {"id": dataset_id}
    for table in ("cleaning_task_inputs", "cleaning_task_runs"):
        c.execute(text(f"DELETE FROM {table} WHERE task_id IN ({tasks})"), params)
    c.execute(
        text(f"""DELETE FROM cleaning_reasons WHERE item_id IN (
            SELECT id FROM cleaning_items WHERE batch_id IN ({batches}))"""),
        params,
    )
    c.execute(text(f"DELETE FROM cleaning_items WHERE batch_id IN ({batches})"), params)
    c.execute(text(f"DELETE FROM cleaning_batches WHERE id IN ({batches})"), params)
    c.execute(text(f"DELETE FROM cleaning_tasks WHERE id IN ({tasks})"), params)
