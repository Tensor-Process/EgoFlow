"""Frozen SQLite delete guards for migrations 0019 and 0020."""

from collections.abc import Iterator


def delete_guards(dataset_scope: str) -> Iterator[str]:
    """Recreate the known guards, preserving the cleaning retry exception.

    dataset_scope is a migration constant evaluated against dataset_versions v.
    Correlate on the version's primary key to avoid scanning every dataset per item.
    """

    def guard(
        name: str, table: str, version: str, message: str, *, when: str = "1"
    ) -> Iterator[str]:
        yield f"DROP TRIGGER {name}"
        yield f"""CREATE TRIGGER {name} BEFORE DELETE ON {table}
            WHEN ({when}) AND NOT EXISTS (
                SELECT 1 FROM dataset_versions v WHERE v.id={version} AND ({dataset_scope})
            )
            BEGIN SELECT RAISE(ABORT,'{message}'); END"""

    yield from guard(
        "gallery_members_sealed_delete",
        "dataset_version_items",
        "OLD.dataset_version_id",
        "dataset version is sealed",
        when="""EXISTS (SELECT 1 FROM dataset_versions WHERE id=OLD.dataset_version_id
                         AND publication_state IN ('published','aborted'))""",
    )

    cleaning = "(SELECT input_version_id FROM cleaning_tasks WHERE id=OLD.task_id)"
    yield from guard(
        "cleaning_task_no_delete",
        "cleaning_tasks",
        "OLD.input_version_id",
        "cleaning task history is immutable",
    )
    yield from guard(
        "cleaning_run_no_delete",
        "cleaning_task_runs",
        cleaning,
        "cleaning run history is immutable",
    )
    yield from guard(
        "cleaning_input_no_delete",
        "cleaning_task_inputs",
        cleaning,
        "cleaning inputs are immutable",
    )

    batch = "(SELECT input_version_id FROM cleaning_tasks WHERE batch_id=OLD.id)"
    item = "(SELECT input_version_id FROM cleaning_tasks WHERE batch_id=OLD.batch_id)"
    reason = """(SELECT t.input_version_id FROM cleaning_items i
                 JOIN cleaning_tasks t ON t.batch_id=i.batch_id WHERE i.id=OLD.item_id)"""
    yield from guard(
        "cleaning_batches_no_delete", "cleaning_batches", batch, "cleaning history is immutable"
    )
    yield from guard(
        "cleaning_items_no_delete", "cleaning_items", item, "cleaning history is immutable"
    )
    yield from guard(
        "cleaning_reasons_no_delete",
        "cleaning_reasons",
        reason,
        "cleaning history is immutable",
        when="""NOT EXISTS (SELECT 1 FROM cleaning_items i
            JOIN cleaning_tasks t ON t.batch_id=i.batch_id
            JOIN cleaning_task_runs r ON r.id=t.active_run_id
            WHERE i.id=OLD.item_id AND i.status='pending' AND t.status='running'
            AND r.status='running' AND OLD.code='EXECUTION_FAILED')""",
    )

    hand = "(SELECT version_id FROM hand_annotation_tasks WHERE id=OLD.task_id)"
    yield from guard(
        "hand_annotation_tasks_no_delete",
        "hand_annotation_tasks",
        "OLD.version_id",
        "hand task history is immutable",
    )
    for table in ("hand_annotation_task_inputs", "hand_annotation_task_runs"):
        yield from guard(f"{table}_no_delete", table, hand, "hand task history is immutable")

    caption = (
        "(SELECT input_version_id FROM semantic_caption_dataset_tasks WHERE task_id=OLD.task_id)"
    )
    yield from guard(
        "semantic_caption_tasks_no_delete",
        "semantic_caption_tasks",
        "(SELECT input_version_id FROM semantic_caption_dataset_tasks WHERE task_id=OLD.id)",
        "caption history is immutable",
    )
    for table in ("semantic_caption_runs", "semantic_caption_windows"):
        yield from guard(f"{table}_no_delete", table, caption, "caption history is immutable")
    yield from guard(
        "semantic_caption_clips_no_delete",
        "semantic_caption_clips",
        caption,
        "semantic lineage is immutable",
    )
    yield from guard(
        "semantic_caption_dataset_tasks_no_delete",
        "semantic_caption_dataset_tasks",
        "OLD.input_version_id",
        "semantic lineage is immutable",
    )
