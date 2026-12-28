"""Versioned annotation intervals and snapshot selections."""

from alembic import op

revision = "0023_segment_sets"
down_revision = "0022_clip_hands"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A. 采集范围、可编辑的动作修订和整套区间。所有时间都是整数微秒。
    op.execute("""CREATE TABLE annotation_scopes (
        id TEXT PRIMARY KEY NOT NULL,
        dataset_id TEXT NOT NULL REFERENCES datasets(id),
        source_revision_id TEXT NOT NULL,
        recording_id TEXT NOT NULL,
        episode_id TEXT REFERENCES episodes(id),
        reference_stream_id TEXT NOT NULL REFERENCES streams(id),
        start_us INTEGER NOT NULL CHECK (start_us >= 0),
        end_us INTEGER NOT NULL CHECK (end_us > start_us),
        created_at TEXT NOT NULL,
        FOREIGN KEY (recording_id, source_revision_id) REFERENCES recordings(id, source_revision_id)
    ) STRICT""")
    op.execute("""CREATE UNIQUE INDEX annotation_scope_identity ON annotation_scopes
        (dataset_id, recording_id, reference_stream_id, ifnull(episode_id, ''), start_us,
            end_us)""")
    op.execute("""CREATE TRIGGER annotation_scope_source BEFORE INSERT ON annotation_scopes
    WHEN NOT EXISTS (
        SELECT 1 FROM recordings r JOIN streams s ON s.recording_id = r.id
        WHERE r.id = NEW.recording_id AND r.source_revision_id = NEW.source_revision_id
          AND s.id = NEW.reference_stream_id AND s.modality = 'rgb'
          AND NEW.end_us <= r.duration_us
          AND (NEW.episode_id IS NULL OR EXISTS (
              SELECT 1 FROM episodes e WHERE e.id = NEW.episode_id AND e.recording_id = r.id
                AND e.start_us = NEW.start_us AND e.end_us = NEW.end_us
          ))
    )
    BEGIN SELECT RAISE(ABORT, 'invalid annotation scope'); END""")
    op.execute("""CREATE TABLE segment_revisions (
        id TEXT PRIMARY KEY NOT NULL,
        scope_id TEXT NOT NULL REFERENCES annotation_scopes(id),
        segment_id TEXT NOT NULL,
        parent_revision_id TEXT,
        track TEXT NOT NULL DEFAULT 'main' CHECK (length(trim(track)) > 0),
        start_us INTEGER NOT NULL CHECK (start_us >= 0),
        end_us INTEGER NOT NULL CHECK (end_us > start_us),
        description TEXT NOT NULL CHECK (length(trim(description)) > 0),
        review_state TEXT NOT NULL
            CHECK (review_state IN ('unreviewed','needs_review','approved','rejected')),
        origin TEXT NOT NULL CHECK (origin IN ('model','human','import','legacy_clip')),
        source_clip_id TEXT REFERENCES semantic_caption_clips(id),
        content_hash TEXT NOT NULL CHECK (length(content_hash) = 64),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (id, scope_id, segment_id),
        FOREIGN KEY (parent_revision_id, scope_id, segment_id)
            REFERENCES segment_revisions(id, scope_id, segment_id),
        CHECK (parent_revision_id IS NOT id),
        CHECK ((origin = 'legacy_clip') = (source_clip_id IS NOT NULL))
    ) STRICT""")
    op.execute(
        """CREATE INDEX segment_identity ON segment_revisions(scope_id, segment_id, content_hash)"""
    )
    op.execute("""CREATE UNIQUE INDEX segment_root ON segment_revisions(scope_id, segment_id)
        WHERE parent_revision_id IS NULL""")
    op.execute("""CREATE TRIGGER segment_within_scope BEFORE INSERT ON segment_revisions
    WHEN NOT EXISTS (
        SELECT 1 FROM annotation_scopes a WHERE a.id = NEW.scope_id
          AND NEW.end_us <= a.end_us - a.start_us
          AND (NEW.source_clip_id IS NULL OR EXISTS (
              SELECT 1 FROM semantic_caption_clips c
              JOIN dataset_version_items i ON i.id = c.input_item_id
              JOIN dataset_versions v ON v.id = i.dataset_version_id
              WHERE c.id = NEW.source_clip_id AND v.dataset_id = a.dataset_id
                AND i.recording_id = a.recording_id AND i.video_stream_id = a.reference_stream_id
                AND c.start_us = a.start_us + NEW.start_us AND c.end_us = a.start_us + NEW.end_us
          ))
    )
    BEGIN SELECT RAISE(ABORT, 'segment out of scope'); END""")
    op.execute("""CREATE TABLE segment_set_revisions (
        id TEXT PRIMARY KEY NOT NULL,
        scope_id TEXT NOT NULL REFERENCES annotation_scopes(id),
        parent_set_id TEXT,
        policy_version TEXT NOT NULL,
        content_hash TEXT NOT NULL CHECK (length(content_hash) = 64),
        segment_count INTEGER NOT NULL CHECK (segment_count >= 0),
        covered_us INTEGER NOT NULL CHECK (covered_us >= 0),
        gap_count INTEGER NOT NULL CHECK (gap_count BETWEEN 0 AND segment_count + 1),
        needs_review_count INTEGER NOT NULL CHECK (needs_review_count BETWEEN 0 AND segment_count),
        created_by TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (id, scope_id),
        FOREIGN KEY (parent_set_id, scope_id) REFERENCES segment_set_revisions(id, scope_id),
        CHECK (parent_set_id IS NOT id)
    ) STRICT""")
    op.execute(
        """CREATE INDEX segment_set_identity ON segment_set_revisions(scope_id, content_hash)"""
    )
    # 先写成员，再插入方案头封存。组合外键阻止跨范围引用。
    op.execute("""CREATE TABLE segment_set_members (
        set_id TEXT NOT NULL,
        scope_id TEXT NOT NULL,
        position INTEGER NOT NULL CHECK (position >= 0),
        segment_id TEXT NOT NULL,
        revision_id TEXT NOT NULL,
        PRIMARY KEY (set_id, position),
        UNIQUE (set_id, segment_id),
        FOREIGN KEY (revision_id, scope_id, segment_id)
            REFERENCES segment_revisions(id, scope_id, segment_id),
        FOREIGN KEY (set_id, scope_id) REFERENCES segment_set_revisions(id, scope_id)
            DEFERRABLE INITIALLY DEFERRED
    ) STRICT""")
    op.execute("""CREATE TRIGGER no_member_after_seal BEFORE INSERT ON segment_set_members
    WHEN EXISTS (SELECT 1 FROM segment_set_revisions WHERE id = NEW.set_id)
    BEGIN SELECT RAISE(ABORT, 'sealed segment set'); END""")
    op.execute("""CREATE TRIGGER validate_segment_set BEFORE INSERT ON segment_set_revisions
    WHEN NEW.segment_count <> (SELECT count(*) FROM segment_set_members WHERE set_id = NEW.id)
      OR EXISTS (SELECT 1 FROM segment_set_members WHERE set_id = NEW.id AND position >=
          NEW.segment_count)
      OR NEW.covered_us > (SELECT end_us - start_us FROM annotation_scopes WHERE id = NEW.scope_id)
      OR (NEW.segment_count = 0) <> (NEW.covered_us = 0)
    BEGIN SELECT RAISE(ABORT, 'invalid segment set'); END""")
    # B. V1 不重算。V2 才允许绑定区间方案。原 validate_snapshot 等触发器继续执行。
    op.execute("""ALTER TABLE dataset_snapshots
        ADD COLUMN manifest_version INTEGER NOT NULL DEFAULT 1
        CHECK (manifest_version IN (1, 2))""")
    op.execute(
        """ALTER TABLE dataset_snapshot_items
            ADD COLUMN segment_set_id TEXT REFERENCES segment_set_revisions(id)"""
    )
    op.execute(
        """CREATE INDEX snapshot_segment_set
            ON dataset_snapshot_items(segment_set_id) WHERE segment_set_id IS NOT NULL"""
    )
    op.execute("""CREATE INDEX snapshot_semantic_selection
        ON dataset_snapshot_items(semantic_id) WHERE semantic_id IS NOT NULL""")
    op.execute("""CREATE TRIGGER snapshot_segment_scope BEFORE INSERT ON dataset_snapshot_items
    WHEN NEW.segment_set_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM segment_set_revisions z JOIN annotation_scopes a ON a.id = z.scope_id
        JOIN dataset_version_items i ON i.id = NEW.item_id
        WHERE z.id = NEW.segment_set_id AND a.dataset_id = NEW.dataset_id
          AND a.recording_id = i.recording_id AND a.source_revision_id = i.source_revision_id
          AND a.reference_stream_id = i.video_stream_id AND i.video_stream_id = NEW.video_stream_id
    )
    BEGIN SELECT RAISE(ABORT, 'snapshot segment scope mismatch'); END""")
    op.execute("""CREATE TRIGGER snapshot_manifest_version BEFORE INSERT ON dataset_snapshots
    WHEN NEW.manifest_version = 1 AND EXISTS (
        SELECT 1 FROM dataset_snapshot_items WHERE snapshot_id = NEW.id AND segment_set_id
            IS NOT NULL
    )
    BEGIN SELECT RAISE(ABORT, 'V1 cannot contain segments'); END""")
    op.execute("""CREATE TABLE annotation_edit_receipts (
        dataset_id TEXT NOT NULL REFERENCES datasets(id),
        request_id TEXT NOT NULL,
        request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
        base_snapshot_id TEXT NOT NULL,
        result_snapshot_id TEXT NOT NULL,
        created_ids_json TEXT NOT NULL DEFAULT '{}'
            CHECK (json_valid(created_ids_json) AND json_type(created_ids_json) = 'object'),
        created_at TEXT NOT NULL,
        PRIMARY KEY (dataset_id, request_id),
        FOREIGN KEY (base_snapshot_id, dataset_id) REFERENCES dataset_snapshots(id, dataset_id),
        FOREIGN KEY (result_snapshot_id, dataset_id) REFERENCES dataset_snapshots(id, dataset_id)
    ) STRICT""")

    for table in (
        "annotation_scopes",
        "segment_revisions",
        "segment_set_members",
        "segment_set_revisions",
        "annotation_edit_receipts",
    ):
        owner = "SELECT 1 FROM datasets WHERE id = OLD.dataset_id"
        if table.startswith("segment_"):
            owner = """SELECT 1 FROM annotation_scopes a JOIN datasets d ON d.id=a.dataset_id
                         WHERE a.id=OLD.scope_id"""
        op.execute(f"""CREATE TRIGGER sealed_update_{table} BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT,'immutable annotation history'); END""")
        op.execute(f"""CREATE TRIGGER sealed_delete_{table} BEFORE DELETE ON {table}
            WHEN EXISTS ({owner})
            BEGIN SELECT RAISE(ABORT,'immutable annotation history'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve annotation history")
