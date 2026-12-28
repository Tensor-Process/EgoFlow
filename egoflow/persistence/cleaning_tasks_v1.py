"""Frozen 0010 schema. Task decisions remain in cleaning_items."""

import sqlite3
from collections.abc import Iterator

SQL = """
DROP TRIGGER member_scope_insert;
DROP TRIGGER member_scope_update;
DROP TRIGGER gallery_members_sealed_insert;
DROP TRIGGER gallery_members_sealed_update;
DROP TRIGGER gallery_members_sealed_delete;
DROP TRIGGER gallery_member_identity;
CREATE TABLE dataset_versions_new (
 id TEXT NOT NULL PRIMARY KEY,
 dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE
 RESTRICT,
 version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer'
 AND version_no>=1),
 import_status TEXT CHECK(import_status IN
 ('created','importing','succeeded','failed')),
 created_at TEXT NOT NULL, imported_at TEXT, directory_uri TEXT,
 stage TEXT NOT NULL DEFAULT 'created',
 total_count INTEGER NOT NULL DEFAULT 0 CHECK(total_count>=0),
 completed_count INTEGER NOT NULL DEFAULT 0
 CHECK(completed_count>=0 AND
 completed_count<=total_count),
 error_code TEXT, error_detail TEXT,
 origin_kind TEXT NOT NULL DEFAULT 'import' CHECK(origin_kind IN
 ('import','cleaning')),
 publication_state TEXT NOT NULL DEFAULT 'draft'
   CHECK(publication_state IN
   ('draft','building','published','failed','aborted')),
 published_at TEXT,
 source_version_id TEXT REFERENCES dataset_versions(id) ON DELETE
 RESTRICT,
 UNIQUE(dataset_id,version_no),
 CHECK((publication_state='published')=(published_at IS NOT
 NULL)),
 CHECK((origin_kind='import' AND import_status IS NOT NULL AND
 source_version_id IS NULL
   AND ((import_status='succeeded')=(imported_at IS NOT NULL))
   AND publication_state=CASE import_status WHEN 'created' THEN
   'draft'
     WHEN 'importing' THEN 'building' WHEN 'succeeded' THEN
     'published' ELSE 'failed' END)
 OR (origin_kind='cleaning' AND import_status IS NULL AND
 imported_at IS NULL
   AND directory_uri IS NULL AND source_version_id IS NOT NULL
   AND source_version_id<>id))
);
INSERT INTO dataset_versions_new
 SELECT
 id,dataset_id,version_no,import_status,created_at,imported_at,directory_uri,stage,
 total_count,completed_count,error_code,error_detail,'import',
 CASE import_status WHEN 'created' THEN 'draft' WHEN 'importing'
 THEN 'building'
 WHEN 'succeeded' THEN 'published' ELSE 'failed'
 END,imported_at,NULL FROM dataset_versions;
DROP TABLE dataset_versions;
ALTER TABLE dataset_versions_new RENAME TO dataset_versions;
ALTER TABLE dataset_version_items ADD COLUMN origin_item_id TEXT
REFERENCES
dataset_version_items(id);
ALTER TABLE dataset_version_items ADD COLUMN cleaning_item_id
TEXT REFERENCES
cleaning_items(id);
CREATE TABLE cleaning_tasks (
 id TEXT NOT NULL PRIMARY KEY,
 task_no INTEGER NOT NULL UNIQUE CHECK(task_no>0),
 input_version_id TEXT NOT NULL REFERENCES dataset_versions(id),
 output_version_id TEXT NOT NULL UNIQUE REFERENCES
 dataset_versions(id),
 batch_id TEXT NOT NULL UNIQUE REFERENCES cleaning_batches(id),
 status TEXT NOT NULL CHECK(status IN
 ('running','paused','completed','terminated')),
 phase TEXT NOT NULL CHECK(phase IN
 ('preparing','starting','scanning','pausing','stopping','publishing','idle','finished')),
 requested_action TEXT CHECK(requested_action IN
 ('pause','terminate')),
 active_run_id TEXT REFERENCES cleaning_task_runs(id),
 input_fingerprint TEXT NOT NULL
 CHECK(length(input_fingerprint)=64),
 policy_version TEXT NOT NULL, config_json TEXT NOT NULL
 CHECK(json_valid(config_json)),
 config_sha256 TEXT NOT NULL CHECK(length(config_sha256)=64),
 input_label_snapshot TEXT NOT NULL, output_label_snapshot TEXT
 NOT NULL,
 submitted_count INTEGER NOT NULL CHECK(submitted_count>0),
 idempotency_key TEXT NOT NULL UNIQUE, request_sha256 TEXT NOT
 NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at
 TEXT, finished_at TEXT,
 last_paused_at TEXT, pause_reason TEXT, termination_reason TEXT,
 last_error_code TEXT,
 CHECK(input_version_id<>output_version_id),
 CHECK((status IN ('completed','terminated'))=(finished_at IS NOT
 NULL)),
 CHECK((status='running' AND phase NOT IN ('idle','finished'))
   OR (status='paused' AND phase='idle' AND requested_action IS
   NULL)
   OR (status IN ('completed','terminated') AND phase='finished'
   AND requested_action IS NULL))
);
CREATE UNIQUE INDEX ux_cleaning_one_active ON cleaning_tasks((1))
WHERE status='running';
CREATE TABLE cleaning_task_runs (
 id TEXT NOT NULL PRIMARY KEY, task_id TEXT NOT NULL REFERENCES
 cleaning_tasks(id),
 run_no INTEGER NOT NULL CHECK(run_no>0), worker_token TEXT NOT
 NULL UNIQUE,
 worker_pid INTEGER,
 status TEXT NOT NULL CHECK(status IN
 ('starting','running','paused','completed','terminated','interrupted','start_failed')),
 started_at TEXT, heartbeat_at TEXT, finished_at TEXT,
 last_item_id TEXT REFERENCES cleaning_items(id), error_code
 TEXT, error_detail TEXT,
 UNIQUE(task_id,run_no)
);
CREATE TABLE cleaning_task_inputs (
 id TEXT NOT NULL PRIMARY KEY, task_id TEXT NOT NULL REFERENCES
 cleaning_tasks(id),
 input_dataset_item_id TEXT NOT NULL REFERENCES
 dataset_version_items(id),
 cleaning_item_id TEXT NOT NULL UNIQUE REFERENCES
 cleaning_items(id),
 position INTEGER NOT NULL CHECK(position>=0),
 source_revision_id TEXT NOT NULL REFERENCES source_revisions(id),
 recording_id TEXT NOT NULL REFERENCES recordings(id),
 video_stream_id TEXT NOT NULL REFERENCES streams(id),
 source_video_asset_id TEXT NOT NULL REFERENCES assets(id),
 expected_video_sha256 TEXT NOT NULL
 CHECK(length(expected_video_sha256)=64),
 sample_name TEXT NOT NULL, created_at TEXT NOT NULL,
 UNIQUE(task_id,position), UNIQUE(task_id,input_dataset_item_id),
 UNIQUE(task_id,video_stream_id)
);
CREATE TRIGGER cleaning_input_scope BEFORE INSERT ON
cleaning_task_inputs
 WHEN NOT EXISTS (SELECT 1 FROM cleaning_tasks t JOIN
 dataset_version_items i
 ON i.dataset_version_id=t.input_version_id JOIN streams s ON
 s.id=i.video_stream_id
 JOIN assets a ON a.id=s.asset_id JOIN cleaning_items ci ON
 ci.batch_id=t.batch_id
 WHERE t.id=NEW.task_id AND t.phase='preparing' AND
 i.id=NEW.input_dataset_item_id
 AND ci.id=NEW.cleaning_item_id AND ci.position=NEW.position
 AND i.source_revision_id=NEW.source_revision_id AND
 i.recording_id=NEW.recording_id
 AND s.id=NEW.video_stream_id AND s.modality='rgb' AND
 a.id=NEW.source_video_asset_id
 AND a.sha256=NEW.expected_video_sha256)
 BEGIN SELECT RAISE(ABORT,'invalid cleaning input snapshot'); END;
CREATE TRIGGER cleaning_input_no_update BEFORE UPDATE ON
cleaning_task_inputs
 BEGIN SELECT RAISE(ABORT,'cleaning inputs are immutable'); END;
CREATE TRIGGER cleaning_input_no_delete BEFORE DELETE ON
cleaning_task_inputs
 BEGIN SELECT RAISE(ABORT,'cleaning inputs are immutable'); END;
CREATE TRIGGER cleaning_task_identity BEFORE UPDATE ON
cleaning_tasks
 WHEN NEW.id<>OLD.id OR NEW.task_no<>OLD.task_no OR
 NEW.input_version_id<>OLD.input_version_id
 OR NEW.output_version_id<>OLD.output_version_id OR
 NEW.batch_id<>OLD.batch_id
 OR NEW.input_fingerprint<>OLD.input_fingerprint OR
 NEW.config_json<>OLD.config_json
 OR NEW.config_sha256<>OLD.config_sha256 OR
 NEW.policy_version<>OLD.policy_version
 OR NEW.submitted_count<>OLD.submitted_count OR
 NEW.idempotency_key<>OLD.idempotency_key
 OR NEW.request_sha256<>OLD.request_sha256 OR
 NEW.created_at<>OLD.created_at
 OR NEW.input_label_snapshot<>OLD.input_label_snapshot
 OR NEW.output_label_snapshot<>OLD.output_label_snapshot
 OR (OLD.started_at IS NOT NULL AND NEW.started_at IS NOT
 OLD.started_at)
 OR OLD.status IN ('completed','terminated')
 BEGIN SELECT
 RAISE(ABORT,'cleaning task identity or terminal state is immutable'); END;
CREATE TRIGGER cleaning_task_no_delete BEFORE DELETE ON
cleaning_tasks
 BEGIN SELECT RAISE(ABORT,'cleaning task history is immutable');
 END;
CREATE TRIGGER cleaning_task_ready BEFORE UPDATE ON cleaning_tasks
 WHEN OLD.phase='preparing' AND (NEW.submitted_count<>(SELECT
 count(*) FROM cleaning_task_inputs
 WHERE task_id=NEW.id) OR NEW.submitted_count<>(SELECT total FROM
 cleaning_batches WHERE
 id=NEW.batch_id))
 BEGIN SELECT RAISE(ABORT,'incomplete cleaning input snapshot');
 END;
CREATE TRIGGER gallery_member_identity BEFORE UPDATE ON
dataset_version_items
 BEGIN SELECT RAISE(ABORT,'dataset membership is immutable'); END;
CREATE TRIGGER gallery_version_identity BEFORE UPDATE ON
dataset_versions
 WHEN NEW.id<>OLD.id OR NEW.dataset_id<>OLD.dataset_id OR
 NEW.version_no<>OLD.version_no
 OR NEW.created_at<>OLD.created_at
 BEGIN SELECT
 RAISE(ABORT,'dataset version identity is immutable'); END;
CREATE TRIGGER gallery_version_sealed BEFORE UPDATE ON
dataset_versions
 WHEN OLD.publication_state IN ('published','aborted')
 BEGIN SELECT RAISE(ABORT,'dataset version is sealed'); END;
CREATE TRIGGER gallery_version_publish BEFORE UPDATE ON
dataset_versions
 WHEN NEW.publication_state='published' AND (
 NEW.total_count<>(SELECT count(*) FROM dataset_version_items
 WHERE dataset_version_id=NEW.id)
 OR NEW.completed_count<>NEW.total_count
 OR (NEW.origin_kind='import' AND (NEW.total_count=0 OR EXISTS (
 SELECT 1 FROM dataset_version_items i LEFT JOIN
 video_preview_bindings p ON
 p.video_stream_id=i.video_stream_id
 LEFT JOIN video_thumbnail_renders r ON r.id=p.base_thumbnail_id
 WHERE i.dataset_version_id=NEW.id AND (r.id IS NULL OR
 r.status<>'ready'))))
 OR (NEW.origin_kind='cleaning' AND NOT EXISTS (SELECT 1 FROM
 cleaning_tasks t
 WHERE t.output_version_id=NEW.id AND t.status='running' AND
 t.phase='publishing'
 AND NOT EXISTS (SELECT 1 FROM cleaning_items ci WHERE
 ci.batch_id=t.batch_id
 AND ci.status NOT IN ('accepted','rejected'))
 AND NEW.total_count=(SELECT count(*) FROM cleaning_items ci
 WHERE ci.batch_id=t.batch_id AND ci.status='accepted'))))
 BEGIN SELECT RAISE(ABORT,'incomplete dataset publication'); END;
DROP TRIGGER cleaning_item_frozen;
DROP TRIGGER cleaning_reasons_no_delete;
CREATE TRIGGER cleaning_item_frozen BEFORE UPDATE ON
cleaning_items
 WHEN OLD.status IN ('accepted','rejected') OR
 (OLD.status='error' AND NOT (NEW.status='pending' AND EXISTS (
 SELECT 1 FROM cleaning_tasks t JOIN cleaning_task_runs r ON
 r.id=t.active_run_id
 WHERE t.batch_id=OLD.batch_id AND t.status='running' AND
 r.status='running')))
 OR NEW.id<>OLD.id OR NEW.batch_id<>OLD.batch_id OR
 NEW.path<>OLD.path
 OR NEW.position<>OLD.position OR
 NEW.relative_path<>OLD.relative_path OR NEW.adapter<>OLD.adapter
 BEGIN SELECT
 RAISE(ABORT,'cleaning identity or terminal result is immutable'); END;
CREATE TRIGGER cleaning_reasons_no_delete BEFORE DELETE ON
cleaning_reasons
 WHEN NOT EXISTS (SELECT 1 FROM cleaning_items ci JOIN
 cleaning_tasks t ON t.batch_id=ci.batch_id
 JOIN cleaning_task_runs r ON r.id=t.active_run_id WHERE
 ci.id=OLD.item_id
 AND ci.status='pending' AND t.status='running' AND
 r.status='running' AND OLD.code='EXECUTION_FAILED')
 BEGIN SELECT RAISE(ABORT,'cleaning history is immutable'); END;

CREATE TRIGGER cleaning_task_scope BEFORE INSERT ON cleaning_tasks
 WHEN NOT EXISTS (SELECT 1 FROM dataset_versions i JOIN dataset_versions o
 ON o.id=NEW.output_version_id JOIN datasets d ON d.id=i.dataset_id
 JOIN cleaning_batches b ON b.id=NEW.batch_id
 WHERE i.id=NEW.input_version_id AND i.publication_state='published'
 AND i.dataset_id=o.dataset_id AND d.deleted_at IS NULL
 AND o.origin_kind='cleaning' AND o.publication_state='building'
 AND o.source_version_id=i.id AND NEW.phase='preparing' AND NEW.status='running'
 AND b.total=NEW.submitted_count AND b.config_sha256=NEW.config_sha256
 AND b.policy_version=NEW.policy_version AND b.status='queued'
 AND NEW.submitted_count=(SELECT count(*) FROM dataset_version_items
 WHERE dataset_version_id=i.id))
 BEGIN SELECT RAISE(ABORT,'invalid cleaning task scope'); END;
CREATE TRIGGER cleaning_run_identity BEFORE UPDATE ON cleaning_task_runs
 WHEN NEW.id<>OLD.id OR NEW.task_id<>OLD.task_id OR NEW.run_no<>OLD.run_no
 OR NEW.worker_token<>OLD.worker_token
 OR OLD.status IN ('paused','completed','terminated','interrupted','start_failed')
 BEGIN SELECT RAISE(ABORT,'cleaning run history is immutable'); END;
CREATE TRIGGER cleaning_run_no_delete BEFORE DELETE ON cleaning_task_runs
 BEGIN SELECT RAISE(ABORT,'cleaning run history is immutable'); END;
CREATE TRIGGER cleaning_active_run_scope BEFORE UPDATE ON cleaning_tasks
 WHEN NEW.active_run_id IS NOT NULL AND NOT EXISTS (
 SELECT 1 FROM cleaning_task_runs r WHERE r.id=NEW.active_run_id AND r.task_id=NEW.id)
 BEGIN SELECT RAISE(ABORT,'invalid cleaning execution owner'); END;
CREATE TRIGGER cleaning_task_complete BEFORE UPDATE ON cleaning_tasks
 WHEN NEW.status='completed' AND NOT EXISTS (
 SELECT 1 FROM dataset_versions v JOIN cleaning_batches b ON b.id=NEW.batch_id
 WHERE v.id=NEW.output_version_id AND v.publication_state='published'
 AND b.status='completed' AND NOT EXISTS (SELECT 1 FROM cleaning_items ci
 WHERE ci.batch_id=b.id AND ci.status NOT IN ('accepted','rejected')))
 BEGIN SELECT RAISE(ABORT,'cleaning results must be published atomically'); END;
CREATE TRIGGER cleaning_fixed_scan BEFORE UPDATE ON cleaning_items
 WHEN EXISTS (SELECT 1 FROM cleaning_task_inputs ti WHERE ti.cleaning_item_id=OLD.id)
 AND (NEW.sha256 IS NOT OLD.sha256 OR (NEW.scan_id IS NOT NULL AND NOT EXISTS (
 SELECT 1 FROM cleaning_task_inputs ti JOIN quality_scans q ON q.id=NEW.scan_id
 WHERE ti.cleaning_item_id=NEW.id AND q.source_revision_id=ti.source_revision_id
 AND q.recording_id=ti.recording_id AND q.stream_id=ti.video_stream_id)))
 BEGIN SELECT RAISE(ABORT,'cleaning scan identity mismatch'); END;

CREATE TRIGGER gallery_cleaning_version_identity BEFORE UPDATE ON dataset_versions
 WHEN (OLD.origin_kind='cleaning' AND (NEW.origin_kind<>OLD.origin_kind
 OR NEW.source_version_id IS NOT OLD.source_version_id))
 OR (OLD.origin_kind='import' AND NEW.origin_kind='cleaning' AND (
 OLD.publication_state<>'draft' OR NEW.publication_state<>'building'
 OR EXISTS (SELECT 1 FROM dataset_version_items WHERE dataset_version_id=OLD.id)
 OR NOT EXISTS (SELECT 1 FROM dataset_versions v WHERE v.id=NEW.source_version_id
 AND v.dataset_id=NEW.dataset_id AND v.publication_state='published')))
 BEGIN SELECT RAISE(ABORT,'cleaning version lineage is immutable'); END;

"""


def statements() -> Iterator[str]:
    pending = ""
    for line in SQL.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise ValueError("incomplete cleaning task migration")
    for operation in ("INSERT", "UPDATE", "DELETE"):
        row = "OLD" if operation == "DELETE" else "NEW"
        yield f"""CREATE TRIGGER gallery_members_sealed_{operation.lower()}
        BEFORE {operation} ON dataset_version_items WHEN EXISTS (SELECT 1 FROM dataset_versions
        WHERE id={row}.dataset_version_id AND publication_state IN ('published','aborted'))
        BEGIN SELECT RAISE(ABORT,'dataset version is sealed'); END"""
    yield """CREATE TRIGGER member_scope_insert BEFORE INSERT ON dataset_version_items
    WHEN NOT EXISTS (SELECT 1 FROM streams s JOIN recordings r ON r.id=s.recording_id
    JOIN source_revisions sr ON sr.id=s.source_revision_id
    JOIN dataset_versions v ON v.id=NEW.dataset_version_id JOIN datasets d ON d.id=v.dataset_id
    WHERE s.id=NEW.video_stream_id AND r.id=NEW.recording_id AND sr.id=NEW.source_revision_id
    AND sr.status='published' AND s.modality='rgb' AND d.deleted_at IS NULL
    AND v.publication_state='building' AND (
    (v.origin_kind='import' AND NEW.origin_item_id IS NULL AND NEW.cleaning_item_id IS NULL)
    OR (v.origin_kind='cleaning' AND EXISTS (SELECT 1 FROM cleaning_tasks t
    JOIN cleaning_task_inputs ti ON ti.task_id=t.id JOIN cleaning_items ci ON
    ci.id=ti.cleaning_item_id
    WHERE t.output_version_id=v.id AND t.status='running' AND t.phase='publishing'
    AND ci.status='accepted' AND NEW.origin_item_id=ti.input_dataset_item_id
    AND NEW.cleaning_item_id=ci.id AND NEW.video_stream_id=ti.video_stream_id
    AND NEW.sample_name=ti.sample_name))))
    BEGIN SELECT RAISE(ABORT,'gallery scope mismatch'); END"""
