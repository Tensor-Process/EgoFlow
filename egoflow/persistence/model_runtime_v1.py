"""Frozen 0013 local inference journal; live GPU metrics stay in memory."""

import sqlite3
from collections.abc import Iterator

SQL = """
CREATE TABLE model_inference_requests (
 id TEXT PRIMARY KEY NOT NULL,
 task_type TEXT NOT NULL CHECK(task_type IN ('cleaning','hand_annotation','semantic_annotation')),
 task_id TEXT NOT NULL CHECK(length(task_id)>0),
 run_id TEXT NOT NULL CHECK(length(run_id)>0),
 server_instance_id TEXT NOT NULL CHECK(length(trim(server_instance_id))>0),
 model_id TEXT NOT NULL CHECK(length(trim(model_id))>0),
 model_revision TEXT NOT NULL CHECK(length(trim(model_revision))>0),
 model_instance_id TEXT, gpu_uuid TEXT,
 input_json TEXT NOT NULL CHECK(json_valid(input_json) AND json_type(input_json)='object'),
 config_json TEXT NOT NULL CHECK(json_valid(config_json) AND json_type(config_json)='object'),
 request_sha256 TEXT NOT NULL CHECK(length(request_sha256)=64
   AND request_sha256 NOT GLOB '*[^0-9a-f]*'),
 status TEXT NOT NULL CHECK(status IN ('queued','running','succeeded','failed','interrupted')),
 result_manifest_asset_id TEXT REFERENCES assets(id),
 error_code TEXT, error_detail TEXT,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
 UNIQUE(task_type,task_id,run_id,request_sha256),
 CHECK((model_instance_id IS NULL)=(gpu_uuid IS NULL)),
 CHECK(model_instance_id IS NULL OR
   (length(trim(model_instance_id))>0 AND length(trim(gpu_uuid))>0)),
 CHECK(status NOT IN ('running','succeeded') OR
   (model_instance_id IS NOT NULL AND started_at IS NOT NULL)),
 CHECK((status IN ('succeeded','failed','interrupted'))=(finished_at IS NOT NULL)),
 CHECK((status='succeeded')=(result_manifest_asset_id IS NOT NULL)),
 CHECK(status NOT IN ('failed','interrupted') OR error_code IS NOT NULL),
 CHECK(status<>'succeeded' OR error_code IS NULL)
);
CREATE INDEX ix_model_request_run ON model_inference_requests(task_type,task_id,run_id);
CREATE INDEX ix_model_request_owner ON model_inference_requests(server_instance_id,status);
CREATE TRIGGER model_request_scope BEFORE INSERT ON model_inference_requests
 WHEN NEW.status<>'queued' OR NEW.model_instance_id IS NOT NULL
 OR NEW.started_at IS NOT NULL OR NEW.error_code IS NOT NULL
 OR NOT (
   (NEW.task_type='cleaning' AND EXISTS (
     SELECT 1 FROM cleaning_tasks t JOIN cleaning_task_runs r ON r.id=t.active_run_id
     WHERE t.id=NEW.task_id AND r.id=NEW.run_id AND r.task_id=t.id
     AND t.status='running' AND t.requested_action IS NULL AND r.status='running'
     AND r.server_instance_id=NEW.server_instance_id))
   OR (NEW.task_type='hand_annotation' AND EXISTS (
     SELECT 1 FROM hand_annotation_tasks t JOIN hand_annotation_task_runs r
       ON r.id=t.active_run_id
     WHERE t.id=NEW.task_id AND r.id=NEW.run_id AND r.task_id=t.id
     AND t.status='running' AND t.requested_action IS NULL AND r.status='running'
     AND r.server_instance_id=NEW.server_instance_id))
   OR (NEW.task_type='semantic_annotation' AND EXISTS (
     SELECT 1 FROM pipeline_jobs j JOIN pipeline_tasks t ON t.job_id=j.id
     JOIN pipeline_task_attempts a ON a.id=t.attempt_id
     WHERE j.id=NEW.task_id AND a.id=NEW.run_id AND a.task_id=t.id
     AND j.status='running' AND j.pause_requested=0 AND t.status='running'
     AND a.status='running' AND a.server_instance_id=NEW.server_instance_id)))
 BEGIN SELECT RAISE(ABORT,'invalid model request execution owner'); END;
CREATE TRIGGER model_request_identity BEFORE UPDATE ON model_inference_requests
 WHEN NEW.id<>OLD.id OR NEW.task_type<>OLD.task_type OR NEW.task_id<>OLD.task_id
 OR NEW.run_id<>OLD.run_id OR NEW.server_instance_id<>OLD.server_instance_id
 OR NEW.model_id<>OLD.model_id OR NEW.model_revision<>OLD.model_revision
 OR NEW.input_json<>OLD.input_json OR NEW.config_json<>OLD.config_json
 OR NEW.request_sha256<>OLD.request_sha256 OR NEW.created_at<>OLD.created_at
 OR OLD.status IN ('succeeded','failed','interrupted')
 OR (OLD.model_instance_id IS NOT NULL AND NEW.model_instance_id IS NOT OLD.model_instance_id)
 OR (OLD.gpu_uuid IS NOT NULL AND NEW.gpu_uuid IS NOT OLD.gpu_uuid)
 OR (OLD.started_at IS NOT NULL AND NEW.started_at IS NOT OLD.started_at)
 BEGIN SELECT RAISE(ABORT,'model request identity or terminal result is immutable'); END;
CREATE TRIGGER model_request_transition BEFORE UPDATE ON model_inference_requests
 WHEN NOT ((OLD.status='queued' AND NEW.status IN ('running','failed','interrupted'))
 OR (OLD.status='running' AND NEW.status IN ('succeeded','failed','interrupted')))
 BEGIN SELECT RAISE(ABORT,'invalid model request state transition'); END;
CREATE TRIGGER model_request_live_owner BEFORE UPDATE ON model_inference_requests
 WHEN NEW.status IN ('running','succeeded') AND NOT (
   (NEW.task_type='cleaning' AND EXISTS (
     SELECT 1 FROM cleaning_tasks t JOIN cleaning_task_runs r ON r.id=t.active_run_id
     WHERE t.id=NEW.task_id AND r.id=NEW.run_id AND r.task_id=t.id
     AND t.status='running' AND r.status='running'
     AND (NEW.status='succeeded' OR t.requested_action IS NULL)
     AND r.server_instance_id=NEW.server_instance_id))
   OR (NEW.task_type='hand_annotation' AND EXISTS (
     SELECT 1 FROM hand_annotation_tasks t JOIN hand_annotation_task_runs r
       ON r.id=t.active_run_id
     WHERE t.id=NEW.task_id AND r.id=NEW.run_id AND r.task_id=t.id
     AND t.status='running' AND r.status='running'
     AND (NEW.status='succeeded' OR t.requested_action IS NULL)
     AND r.server_instance_id=NEW.server_instance_id))
   OR (NEW.task_type='semantic_annotation' AND EXISTS (
     SELECT 1 FROM pipeline_jobs j JOIN pipeline_tasks t ON t.job_id=j.id
     JOIN pipeline_task_attempts a ON a.id=t.attempt_id
     WHERE j.id=NEW.task_id AND a.id=NEW.run_id AND a.task_id=t.id
     AND j.status='running' AND t.status='running' AND a.status='running'
     AND (NEW.status='succeeded' OR j.pause_requested=0)
     AND a.server_instance_id=NEW.server_instance_id)))
 BEGIN SELECT RAISE(ABORT,'stale model request execution owner'); END;
CREATE TRIGGER model_request_no_delete BEFORE DELETE ON model_inference_requests
 BEGIN SELECT RAISE(ABORT,'model inference history is immutable'); END;
"""


def statements() -> Iterator[str]:
    pending = ""
    for line in SQL.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise RuntimeError("incomplete model runtime schema")
