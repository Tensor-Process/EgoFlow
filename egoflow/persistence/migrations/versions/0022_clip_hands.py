"""Frame-aligned hand artifacts derived from the task's pinned snapshot."""

from alembic import op

revision = "0022_clip_hands"
down_revision = "0021_versioning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Keep the source native/normalization IDs for attribution. The clip has
    # its own immutable artifact and never impersonates a new inference run.
    op.execute("""ALTER TABLE annotation_revisions ADD COLUMN
        source_clip_id TEXT REFERENCES semantic_caption_clips(id)""")
    op.execute("""ALTER TABLE annotation_revisions ADD COLUMN
        clip_artifact_id TEXT REFERENCES assets(id)""")
    op.execute("""ALTER TABLE annotation_revisions ADD COLUMN
        clip_thumbnail_id TEXT REFERENCES assets(id)""")
    op.execute("""CREATE UNIQUE INDEX hand_by_source_clip
        ON annotation_revisions(source_clip_id) WHERE source_clip_id IS NOT NULL""")

    original: str = (
        op.get_bind()
        .exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='trigger' AND name='annotation_source'"
        )
        .scalar_one()
    )
    header, rest = original.split(" WHEN", 1)
    condition, action = rest.split("BEGIN SELECT", 1)
    op.execute("DROP TRIGGER annotation_source")
    op.execute(f"""{header} WHEN
        (NEW.source_clip_id IS NULL AND (NEW.clip_artifact_id IS NOT NULL OR
            NEW.clip_thumbnail_id IS NOT NULL OR {condition}))
        OR (NEW.source_clip_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM semantic_caption_clips clip
            JOIN dataset_task_outputs t ON t.task_id=clip.task_id AND t.kind='semantic'
            JOIN dataset_snapshot_items x ON x.snapshot_id=t.input_id
                AND x.item_id=clip.input_item_id
            JOIN annotation_revisions p ON p.id=x.hand_id
            JOIN assets a ON a.id=NEW.clip_artifact_id AND a.managed=1
            WHERE clip.id=NEW.source_clip_id AND clip.video_stream_id=NEW.video_stream_id
            AND NEW.kind='hand' AND p.kind='hand' AND p.dataset_id=NEW.dataset_id
            AND t.dataset_id=NEW.dataset_id AND p.id=NEW.parent_id
            AND p.calibration_id=NEW.calibration_id AND x.calibration_id=NEW.calibration_id
            AND p.native_id IS NEW.native_id AND p.normalization_id IS NEW.normalization_id
            AND a.media_type=CASE WHEN p.native_id IS NULL THEN 'application/x-npz'
                ELSE 'application/x-hdf5' END
            AND (NEW.clip_thumbnail_id IS NULL OR EXISTS (SELECT 1 FROM assets
                WHERE id=NEW.clip_thumbnail_id AND managed=1 AND media_type='image/jpeg'))))
        BEGIN SELECT{action}""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve clip annotations")
