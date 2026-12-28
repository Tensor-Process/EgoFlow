"""Publish caption clips as independent, traceable dataset versions."""

import re

from alembic import op
from sqlalchemy import text

revision = "0016_caption_dataset_versions"
down_revision = "0015_semantic_caption"
branch_labels = None
depends_on = None


def upgrade() -> None:
    c = op.get_bind()
    trigger_rows = list(
        c.execute(
            text(
                "SELECT name,sql FROM sqlite_master WHERE type='trigger' "
                "AND sql LIKE '%dataset_versions%'"
            )
        )
    )
    triggers = [(str(name), str(sql)) for name, sql in trigger_rows]
    for name, _ in triggers:
        op.execute(f'DROP TRIGGER "{name}"')
    ddl: str = c.execute(
        text("SELECT sql FROM sqlite_master WHERE type='table' AND name='dataset_versions'")
    ).scalar_one()
    ddl = re.sub(
        r'CREATE TABLE "?dataset_versions"?', "CREATE TABLE dataset_versions_next", ddl, count=1
    )
    ddl = ddl.replace("('import','cleaning')", "('import','cleaning','semantic')")
    ddl = ddl.replace("origin_kind='cleaning' AND", "origin_kind IN ('cleaning','semantic') AND")
    op.execute(ddl)
    op.execute("INSERT INTO dataset_versions_next SELECT * FROM dataset_versions")
    op.execute("DROP TABLE dataset_versions")
    op.execute("ALTER TABLE dataset_versions_next RENAME TO dataset_versions")
    op.execute("""CREATE TABLE semantic_caption_dataset_tasks (
      task_id TEXT PRIMARY KEY REFERENCES semantic_caption_tasks(id),
      task_no INTEGER NOT NULL UNIQUE,
      input_version_id TEXT NOT NULL REFERENCES dataset_versions(id),
      output_version_id TEXT NOT NULL UNIQUE REFERENCES dataset_versions(id),
      input_label TEXT NOT NULL, output_label TEXT NOT NULL,
      CHECK(input_version_id<>output_version_id))""")
    op.execute("""CREATE TABLE semantic_caption_samples (
      task_id TEXT NOT NULL REFERENCES semantic_caption_tasks(id),
      input_item_id TEXT NOT NULL REFERENCES dataset_version_items(id),
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','completed')),
      PRIMARY KEY(task_id,input_item_id))""")
    op.execute("""CREATE TABLE semantic_caption_clips (
      id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES semantic_caption_tasks(id),
      input_item_id TEXT NOT NULL REFERENCES dataset_version_items(id),
      output_item_id TEXT NOT NULL UNIQUE,
      source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
      recording_id TEXT NOT NULL REFERENCES recordings(id),
      video_stream_id TEXT NOT NULL REFERENCES streams(id),
      video_asset_id TEXT NOT NULL REFERENCES assets(id),
      sample_name TEXT NOT NULL, start_us INTEGER NOT NULL CHECK(start_us>=0),
      end_us INTEGER NOT NULL CHECK(end_us>start_us), description TEXT NOT NULL,
      needs_review INTEGER NOT NULL CHECK(needs_review IN (0,1)),
      provenance_json TEXT NOT NULL CHECK(json_valid(provenance_json)),
      UNIQUE(task_id,sample_name))""")
    semantic_member = """SELECT 1 FROM semantic_caption_clips clip
      JOIN semantic_caption_dataset_tasks dt ON dt.task_id=clip.task_id
      JOIN semantic_caption_tasks t ON t.id=dt.task_id
      JOIN dataset_versions v ON v.id=dt.output_version_id
      JOIN streams s ON s.id=clip.video_stream_id
      WHERE v.id=NEW.dataset_version_id AND v.origin_kind='semantic'
      AND v.publication_state='building' AND t.status='running'
      AND clip.output_item_id=NEW.id AND clip.input_item_id=NEW.origin_item_id
      AND clip.sample_name=NEW.sample_name AND clip.video_stream_id=NEW.video_stream_id
      AND clip.source_revision_id=NEW.source_revision_id AND clip.recording_id=NEW.recording_id
      AND s.asset_id=clip.video_asset_id AND NEW.cleaning_item_id IS NULL"""
    for name, sql in triggers:
        if name == "member_scope_insert":
            sql = sql.replace(
                "BEGIN SELECT RAISE", f"AND NOT EXISTS ({semantic_member}) BEGIN SELECT RAISE"
            )
        op.execute(sql)
    op.execute("""CREATE TRIGGER semantic_version_publish BEFORE UPDATE ON dataset_versions
      WHEN NEW.origin_kind='semantic' AND NEW.publication_state='published' AND NOT EXISTS (
      SELECT 1 FROM semantic_caption_dataset_tasks dt JOIN semantic_caption_tasks t ON
      t.id=dt.task_id
      WHERE dt.output_version_id=NEW.id AND t.status='running'
      AND t.requested_action IS NULL
      AND NOT EXISTS(SELECT 1 FROM semantic_caption_windows WHERE task_id=t.id AND
      status<>'succeeded')
      AND NOT EXISTS(SELECT 1 FROM semantic_caption_samples WHERE task_id=t.id AND
      status<>'completed')
      AND NEW.total_count=(SELECT count(*) FROM semantic_caption_clips WHERE task_id=t.id))
      BEGIN SELECT RAISE(ABORT,'incomplete semantic version'); END""")
    op.execute("""CREATE TRIGGER semantic_version_lineage BEFORE UPDATE ON dataset_versions
      WHEN OLD.origin_kind='semantic' AND (NEW.origin_kind<>OLD.origin_kind
      OR NEW.source_version_id IS NOT OLD.source_version_id)
      BEGIN SELECT RAISE(ABORT,'semantic lineage is immutable'); END""")
    op.execute("""CREATE TRIGGER semantic_clip_scope BEFORE INSERT ON semantic_caption_clips
      WHEN NOT EXISTS (
      SELECT 1 FROM semantic_caption_dataset_tasks dt
      JOIN semantic_caption_tasks t ON t.id=dt.task_id
      JOIN semantic_caption_runs run ON run.id=t.active_run_id
      JOIN dataset_version_items i ON i.id=NEW.input_item_id
      JOIN streams s ON s.id=NEW.video_stream_id
      JOIN recordings r ON r.id=NEW.recording_id
      JOIN source_revisions sr ON sr.id=NEW.source_revision_id
      JOIN semantic_caption_windows w ON w.task_id=t.id
      WHERE dt.task_id=NEW.task_id AND t.status='running' AND run.status='running'
      AND i.dataset_version_id=dt.input_version_id AND s.recording_id=r.id
      AND r.source_revision_id=sr.id AND sr.status='published' AND s.asset_id=NEW.video_asset_id
      AND s.id<>i.video_stream_id AND w.status='succeeded'
      AND w.normalization_id=json_extract(NEW.provenance_json,'$.normalization_id')
      AND json_extract(w.source_json,'$.input_item_id')=NEW.input_item_id)
      BEGIN SELECT RAISE(ABORT,'invalid semantic clip lineage'); END""")
    op.execute("""CREATE TRIGGER semantic_sample_owner BEFORE UPDATE ON semantic_caption_samples
      WHEN OLD.status='completed' OR NEW.task_id<>OLD.task_id
      OR NEW.input_item_id<>OLD.input_item_id OR NOT EXISTS (
      SELECT 1 FROM semantic_caption_tasks t JOIN semantic_caption_runs r ON r.id=t.active_run_id
      WHERE t.id=NEW.task_id AND t.status='running' AND r.status='running')
      BEGIN SELECT RAISE(ABORT,'invalid semantic sample owner'); END""")
    op.execute("""CREATE TRIGGER semantic_task_publish BEFORE UPDATE ON semantic_caption_tasks
      WHEN NEW.status='completed' AND EXISTS (
      SELECT 1 FROM semantic_caption_dataset_tasks dt JOIN dataset_versions v
      ON v.id=dt.output_version_id WHERE dt.task_id=NEW.id AND v.publication_state<>'published')
      BEGIN SELECT RAISE(ABORT,'semantic version must be published'); END""")
    for table in ("semantic_caption_dataset_tasks", "semantic_caption_clips"):
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} "
                "BEGIN SELECT RAISE(ABORT,'semantic lineage is immutable'); END"
            )


def downgrade() -> None:
    raise RuntimeError("restore a verified backup instead of discarding clip lineage")
