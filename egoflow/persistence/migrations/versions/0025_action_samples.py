"""Permit several immutable action samples to share a recording and its assets."""

import re

from alembic import op

revision = "0025_action_samples"
down_revision = "0024_caption_results"
branch_labels = None
depends_on = None


# Keep every existing column, FK, explicit index and trigger. Only the migration
# connection has foreign keys disabled, and it checks the full DB before commit.
def _membership() -> None:
    c = op.get_bind()
    tables = ("dataset_versions", "dataset_version_items", "dataset_snapshot_items")
    schema = c.exec_driver_sql(
        "SELECT name,tbl_name,type,sql FROM sqlite_schema WHERE sql IS NOT NULL ORDER BY rowid"
    ).all()
    triggers = [
        r
        for r in schema
        if r.type == "trigger" and (r.tbl_name in tables or any(t in r.sql for t in tables))
    ]
    for r in triggers:
        c.exec_driver_sql(f'DROP TRIGGER "{r.name}"')
    for table in tables:
        ddl = next(r.sql for r in schema if r.type == "table" and r.name == table)
        ddl = re.sub(
            r'CREATE TABLE "?' + table + r'"?\s*\(', f"CREATE TABLE {table}_next (", ddl, count=1
        )
        if table == "dataset_versions":
            if ddl.count("'semantic','merge'") != 2:
                raise RuntimeError("unexpected dataset version constraints")
            ddl = ddl.replace("'semantic','merge'", "'semantic','merge','split'")
        elif table == "dataset_version_items":
            ddl, n = re.subn(
                r"UNIQUE\(dataset_version_id,\s*video_stream_id\)",
                "action_id TEXT REFERENCES action_samples(id), "
                "UNIQUE(dataset_version_id,action_id)",
                ddl,
            )
            if n != 1:
                raise RuntimeError("unexpected member constraints")
        else:
            ddl, n = re.subn(
                r"PRIMARY KEY\(snapshot_id,video_stream_id\),\s*UNIQUE\(snapshot_id,item_id\)",
                "PRIMARY KEY(snapshot_id,item_id)",
                ddl,
            )
            if n != 1:
                raise RuntimeError("unexpected snapshot constraints")
        columns = ",".join(r.name for r in c.exec_driver_sql(f"PRAGMA table_info({table})"))
        c.exec_driver_sql(ddl)
        c.exec_driver_sql(f"INSERT INTO {table}_next ({columns}) SELECT {columns} FROM {table}")
        c.exec_driver_sql(f"DROP TABLE {table}")
        c.exec_driver_sql(f"ALTER TABLE {table}_next RENAME TO {table}")
        for r in schema:
            if r.type == "index" and r.tbl_name == table:
                c.exec_driver_sql(r.sql)
    for r in triggers:
        sql = r.sql
        if r.name == "member_scope_insert":
            # Logical rows have a separate, stricter scope check below.
            sql = sql.replace("WHEN NOT EXISTS", "WHEN NEW.action_id IS NULL AND NOT EXISTS", 1)
        c.exec_driver_sql(sql)
    op.execute("""CREATE UNIQUE INDEX physical_version_stream
        ON dataset_version_items(dataset_version_id,video_stream_id) WHERE action_id IS NULL""")
    op.execute(
        "CREATE INDEX snapshot_stream ON dataset_snapshot_items(snapshot_id,video_stream_id)"
    )


def upgrade() -> None:
    op.execute("""CREATE TABLE action_samples(
        id TEXT PRIMARY KEY NOT NULL,
        dataset_id TEXT NOT NULL,
        parent_snapshot_id TEXT NOT NULL,
        parent_item_id TEXT NOT NULL,
        segment_set_id TEXT NOT NULL REFERENCES segment_set_revisions(id),
        revision_id TEXT NOT NULL REFERENCES segment_revisions(id),
        start_us INTEGER NOT NULL CHECK(start_us>=0),
        end_us INTEGER NOT NULL CHECK(end_us>start_us),
        first_frame INTEGER NOT NULL CHECK(first_frame>=0),
        stop_frame INTEGER NOT NULL CHECK(stop_frame>first_frame),
        first_pts_us INTEGER NOT NULL CHECK(first_pts_us>=start_us AND first_pts_us<end_us),
        auxiliary_asset_id TEXT REFERENCES assets(id),
        UNIQUE(parent_snapshot_id,parent_item_id,revision_id),
        FOREIGN KEY(parent_snapshot_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id),
        FOREIGN KEY(parent_snapshot_id,parent_item_id)
          REFERENCES dataset_snapshot_items(snapshot_id,item_id)
    ) STRICT""")
    _membership()
    op.execute("""CREATE TABLE action_splits(
        snapshot_id TEXT PRIMARY KEY NOT NULL,
        dataset_id TEXT NOT NULL,
        branch_id TEXT NOT NULL REFERENCES dataset_branches(id),
        spec TEXT NOT NULL CHECK(json_valid(spec)),
        FOREIGN KEY(snapshot_id,dataset_id) REFERENCES dataset_snapshots(id,dataset_id)
    ) STRICT""")
    op.execute("""CREATE TRIGGER action_source BEFORE INSERT ON action_samples
        WHEN NOT EXISTS (
          SELECT 1 FROM dataset_snapshot_items x
          JOIN dataset_version_items i ON i.id=x.item_id AND i.action_id IS NULL
          JOIN segment_set_members m ON m.set_id=x.segment_set_id
          JOIN segment_revisions r ON r.id=m.revision_id
          JOIN annotation_scopes a ON a.id=r.scope_id
          WHERE x.snapshot_id=NEW.parent_snapshot_id AND x.item_id=NEW.parent_item_id
            AND x.dataset_id=NEW.dataset_id AND x.segment_set_id=NEW.segment_set_id
            AND r.id=NEW.revision_id AND r.review_state!='rejected'
            AND a.start_us+r.start_us=NEW.start_us AND a.start_us+r.end_us=NEW.end_us
        ) BEGIN SELECT RAISE(ABORT,'invalid action source'); END""")
    op.execute("""CREATE TRIGGER action_member BEFORE INSERT ON dataset_version_items
        WHEN (NEW.action_id IS NULL AND EXISTS (
          SELECT 1 FROM dataset_versions v WHERE v.id=NEW.dataset_version_id
            AND v.origin_kind='split'))
        OR (NEW.action_id IS NOT NULL AND NOT EXISTS (
          SELECT 1 FROM action_samples a JOIN dataset_versions v ON v.dataset_id=a.dataset_id
          JOIN dataset_version_items i ON i.id=a.parent_item_id
          JOIN dataset_version_items origin ON origin.id=NEW.origin_item_id
          JOIN dataset_versions pv ON pv.id=origin.dataset_version_id AND pv.dataset_id=v.dataset_id
          WHERE v.id=NEW.dataset_version_id AND v.publication_state='building'
            AND a.id=NEW.action_id AND pv.publication_state='published'
            AND i.video_stream_id=NEW.video_stream_id AND i.recording_id=NEW.recording_id
            AND i.source_revision_id=NEW.source_revision_id AND NEW.cleaning_item_id IS NULL
            AND ((v.origin_kind='split' AND origin.id=i.id AND v.source_version_id=pv.id)
              OR (v.origin_kind='merge' AND origin.action_id=a.id
                 AND origin.sample_name=NEW.sample_name))
        )) BEGIN SELECT RAISE(ABORT,'invalid action member'); END""")
    op.execute("""CREATE TRIGGER action_layers BEFORE INSERT ON dataset_snapshot_items
        WHEN EXISTS (
          SELECT 1 FROM dataset_version_items i JOIN action_samples a ON a.id=i.action_id
          JOIN dataset_snapshot_items p ON p.snapshot_id=a.parent_snapshot_id
            AND p.item_id=a.parent_item_id
          WHERE i.id=NEW.item_id AND (NEW.hand_id IS NOT p.hand_id
            OR NEW.calibration_id IS NOT p.calibration_id OR NEW.segment_set_id IS NOT NULL
            OR NEW.semantic_id IS NULL)
        ) BEGIN SELECT RAISE(ABORT,'incorrect inherited layers'); END""")
    op.execute("""CREATE TRIGGER action_manifest BEFORE INSERT ON dataset_snapshots
        WHEN EXISTS (
          SELECT 1 FROM dataset_version_items i JOIN action_samples a ON a.id=i.action_id
          WHERE i.dataset_version_id=NEW.version_id AND (NEW.manifest_version<>2 OR
            (NEW.operation='split' AND NOT EXISTS (
              SELECT 1 FROM dataset_snapshot_parents p WHERE p.snapshot_id=NEW.id
                AND p.parent_id=a.parent_snapshot_id AND p.position=0)))
        ) BEGIN SELECT RAISE(ABORT,'invalid action snapshot'); END""")
    for name in ("action_samples", "action_splits"):
        op.execute(f"""CREATE TRIGGER sealed_update_{name} BEFORE UPDATE ON {name}
            BEGIN SELECT RAISE(ABORT,'immutable action'); END""")
        op.execute(f"""CREATE TRIGGER sealed_delete_{name} BEFORE DELETE ON {name}
            WHEN EXISTS(SELECT 1 FROM datasets WHERE id=OLD.dataset_id)
            BEGIN SELECT RAISE(ABORT,'immutable action'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve logical action samples")
