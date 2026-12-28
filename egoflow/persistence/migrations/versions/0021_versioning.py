"""Immutable manifests over published sample sets."""

import re

from alembic import op

from egoflow.persistence.versioning.initial_v1 import backfill

revision = "0021_versioning"
down_revision = "0020_dataset_delete_guards"
branch_labels = None
depends_on = None


def _enable_merge_sets() -> None:
    c = op.get_bind()
    triggers = c.exec_driver_sql(
        "SELECT name,sql FROM sqlite_master WHERE type='trigger' AND sql LIKE '%dataset_versions%'"
    ).all()
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    ddl: str = c.exec_driver_sql(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='dataset_versions'"
    ).scalar_one()
    ddl = re.sub(
        r'CREATE TABLE "?dataset_versions"?', "CREATE TABLE dataset_versions_next", ddl, count=1
    )
    op.execute(ddl.replace("'cleaning','semantic'", "'cleaning','semantic','merge'"))
    op.execute("INSERT INTO dataset_versions_next SELECT * FROM dataset_versions")
    op.execute("DROP TABLE dataset_versions")
    op.execute("ALTER TABLE dataset_versions_next RENAME TO dataset_versions")
    for name, statement in triggers:
        sql = str(statement)
        if name == "member_scope_insert":
            sql = sql.replace(
                "BEGIN SELECT RAISE",
                """AND NOT EXISTS (
                SELECT 1 FROM dataset_versions v JOIN dataset_versions origin
                ON origin.dataset_id=v.dataset_id JOIN dataset_version_items i
                ON i.dataset_version_id=origin.id
                WHERE v.id=NEW.dataset_version_id AND v.origin_kind='merge'
                AND v.publication_state='building' AND origin.publication_state='published'
                AND i.id=NEW.origin_item_id AND i.video_stream_id=NEW.video_stream_id
                AND i.recording_id=NEW.recording_id AND i.source_revision_id=NEW.source_revision_id
                AND i.sample_name=NEW.sample_name AND NEW.cleaning_item_id IS NULL)
                BEGIN SELECT RAISE""",
            )
        op.execute(sql)


def upgrade() -> None:
    _enable_merge_sets()
    op.execute("""CREATE TABLE dataset_snapshots (
        id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id),
        snapshot_no INTEGER NOT NULL CHECK(snapshot_no>0), version_id TEXT
          NOT NULL REFERENCES dataset_versions(id),
        operation TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL, source_id TEXT REFERENCES dataset_snapshots(id),
        request_id TEXT, request_sha256 TEXT, UNIQUE(dataset_id, snapshot_no),
        UNIQUE(dataset_id,request_id), UNIQUE(id,dataset_id))""")
    op.execute("""CREATE TABLE dataset_snapshot_parents (
        dataset_id TEXT NOT NULL, snapshot_id TEXT NOT NULL,
        parent_id TEXT NOT NULL, position INTEGER NOT NULL CHECK(position IN (0,1)),
        PRIMARY KEY(snapshot_id,position), UNIQUE(snapshot_id,parent_id),
        FOREIGN KEY(parent_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id),
        FOREIGN KEY(snapshot_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id)
        DEFERRABLE INITIALLY DEFERRED)""")
    op.execute("""CREATE TABLE dataset_branches (
        id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id),
        name TEXT NOT NULL COLLATE NOCASE, head_id TEXT NOT NULL, created_at TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
        UNIQUE(dataset_id,name), CHECK(name<>'main' OR archived=0),
        FOREIGN KEY(head_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id))""")
    op.execute("""CREATE TABLE dataset_releases (
        id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, name TEXT NOT NULL COLLATE NOCASE,
        snapshot_id TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(dataset_id,name),
        FOREIGN KEY(snapshot_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id))""")
    op.execute("""CREATE TABLE annotation_revisions (
        id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id),
        video_stream_id TEXT NOT NULL REFERENCES streams(id), kind TEXT NOT NULL,
        native_id TEXT REFERENCES egodex_annotations(id),
        normalization_id TEXT REFERENCES hand_pose_normalizations(id),
        clip_id TEXT REFERENCES semantic_caption_clips(id),
        calibration_id TEXT REFERENCES camera_calibrations(id),
        description TEXT, parent_id TEXT REFERENCES annotation_revisions(id),
          created_at TEXT NOT NULL,
        CHECK((kind='hand' AND description IS NULL AND calibration_id IS NOT NULL
          AND (native_id IS NULL)<>(normalization_id IS NULL) AND clip_id IS NULL)
          OR (kind='semantic' AND description IS NOT NULL AND normalization_id IS NULL
          AND (native_id IS NULL OR clip_id IS NULL))))""")
    op.execute("""CREATE INDEX annotation_by_sample
        ON annotation_revisions(dataset_id,video_stream_id,kind)""")
    op.execute("""CREATE INDEX snapshots_by_version ON dataset_snapshots(version_id)""")
    op.execute("""CREATE INDEX snapshot_parents_by_dataset
        ON dataset_snapshot_parents(dataset_id,position)""")
    op.execute("""CREATE TABLE dataset_snapshot_items (
        dataset_id TEXT NOT NULL, snapshot_id TEXT NOT NULL,
        item_id TEXT NOT NULL REFERENCES dataset_version_items(id),
        video_stream_id TEXT NOT NULL REFERENCES streams(id),
        hand_id TEXT REFERENCES annotation_revisions(id), semantic_id TEXT
          REFERENCES annotation_revisions(id),
        calibration_id TEXT REFERENCES camera_calibrations(id),
        PRIMARY KEY(snapshot_id,video_stream_id), UNIQUE(snapshot_id,item_id),
        FOREIGN KEY(snapshot_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id)
        DEFERRABLE INITIALLY DEFERRED)""")
    op.execute("""CREATE TABLE dataset_merge_plans (
        id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL REFERENCES datasets(id),
        request_id TEXT NOT NULL, spec TEXT NOT NULL CHECK(json_valid(spec)),
        base_id TEXT REFERENCES dataset_snapshots(id), choices TEXT NOT NULL DEFAULT '{}',
        revision INTEGER NOT NULL DEFAULT 0, result_id TEXT REFERENCES dataset_snapshots(id),
        cancelled INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
          UNIQUE(dataset_id,request_id))""")
    op.execute("""CREATE TABLE dataset_task_outputs (
        task_id TEXT PRIMARY KEY, kind TEXT NOT NULL, dataset_id TEXT NOT
          NULL REFERENCES datasets(id),
        branch_id TEXT NOT NULL REFERENCES dataset_branches(id), input_id
          TEXT NOT NULL REFERENCES dataset_snapshots(id),
        revision INTEGER NOT NULL, result_id TEXT REFERENCES dataset_snapshots(id),
        state TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL)""")
    op.execute("""CREATE TRIGGER annotation_source BEFORE INSERT ON annotation_revisions WHEN
        (NEW.native_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM egodex_annotations n WHERE n.id=NEW.native_id
            AND n.video_stream_id=NEW.video_stream_id AND (
            (NEW.kind='hand' AND n.has_hand=1 AND NEW.calibration_id=n.calibration_id)
            OR (NEW.kind='semantic' AND
                NEW.description=json_extract(n.summary_json,'$.description')))))
        OR (NEW.normalization_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM hand_pose_normalizations m JOIN hand_pose_annotations a
            ON a.id=m.annotation_id WHERE m.id=NEW.normalization_id AND a.status='succeeded'
            AND a.video_stream_id=NEW.video_stream_id AND a.calibration_id=NEW.calibration_id))
        OR (NEW.clip_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM semantic_caption_clips s WHERE s.id=NEW.clip_id
            AND s.video_stream_id=NEW.video_stream_id AND s.description=NEW.description))
        OR (NEW.parent_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM annotation_revisions a WHERE a.id=NEW.parent_id
            AND a.kind=NEW.kind AND a.dataset_id=NEW.dataset_id
            AND a.video_stream_id=NEW.video_stream_id))
        BEGIN SELECT RAISE(ABORT,'annotation source mismatch'); END""")
    op.execute("""CREATE TRIGGER validate_snapshot BEFORE INSERT ON dataset_snapshots WHEN
        (NEW.source_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM dataset_snapshots
          WHERE id=NEW.source_id AND dataset_id=NEW.dataset_id))
        OR (SELECT count(*) FROM dataset_snapshot_parents WHERE snapshot_id=NEW.id)
           <> CASE NEW.operation WHEN 'import' THEN 0 WHEN 'merge_full' THEN 2 ELSE 1 END
        OR EXISTS (SELECT 1 FROM dataset_snapshot_parents p
          LEFT JOIN dataset_snapshots parent ON parent.id=p.parent_id
          WHERE p.snapshot_id=NEW.id AND (parent.id IS NULL OR parent.dataset_id<>NEW.dataset_id
          OR parent.snapshot_no>=NEW.snapshot_no OR (p.position=1 AND NEW.operation<>'merge_full')))
        OR
        NOT EXISTS (SELECT 1 FROM dataset_versions v WHERE v.id=NEW.version_id
          AND v.dataset_id=NEW.dataset_id AND v.publication_state='published'
          AND v.total_count=(SELECT count(*) FROM dataset_snapshot_items WHERE snapshot_id=NEW.id))
        OR EXISTS (SELECT 1 FROM dataset_snapshot_items x
          JOIN dataset_version_items i ON i.id=x.item_id
          LEFT JOIN annotation_revisions h ON h.id=x.hand_id
          LEFT JOIN annotation_revisions s ON s.id=x.semantic_id
          WHERE x.snapshot_id=NEW.id AND (x.dataset_id<>NEW.dataset_id OR
            i.dataset_version_id<>NEW.version_id
          OR x.video_stream_id<>i.video_stream_id OR (x.hand_id IS NOT NULL AND
          (h.kind IS NOT 'hand' OR h.dataset_id<>NEW.dataset_id OR
            h.video_stream_id<>x.video_stream_id
          OR h.calibration_id IS NOT x.calibration_id)) OR (x.semantic_id IS NOT NULL AND
          (s.kind IS NOT 'semantic' OR s.dataset_id<>NEW.dataset_id OR
            s.video_stream_id<>x.video_stream_id))))
        BEGIN SELECT RAISE(ABORT,'invalid snapshot'); END""")
    for table in ("dataset_snapshot_parents", "dataset_snapshot_items"):
        op.execute(f"""CREATE TRIGGER sealed_insert_{table} BEFORE INSERT ON {table}
            WHEN EXISTS(SELECT 1 FROM dataset_snapshots WHERE id=NEW.snapshot_id)
            BEGIN SELECT RAISE(ABORT,'sealed snapshot'); END""")
    for table in (
        "dataset_snapshots",
        "dataset_snapshot_parents",
        "dataset_snapshot_items",
        "dataset_releases",
        "annotation_revisions",
    ):
        op.execute(f"""CREATE TRIGGER sealed_update_{table} BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT,'immutable history'); END""")
        op.execute(f"""CREATE TRIGGER sealed_delete_{table} BEFORE DELETE ON {table}
            WHEN EXISTS(SELECT 1 FROM datasets WHERE id=OLD.dataset_id)
            BEGIN SELECT RAISE(ABORT,'immutable history'); END""")
    backfill(op.get_bind())


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve dataset history")
