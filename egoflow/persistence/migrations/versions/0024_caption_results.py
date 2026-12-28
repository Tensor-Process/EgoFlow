"""Allow caption tasks to keep the input sample set."""

from alembic import op

revision = "0024_caption_results"
down_revision = "0023_segment_sets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # C. 保留旧语义任务。0022 没有指向这张表的入向外键，其他表上的触发器仍按原表名查找。
    # 重建时恢复该表自身的两条保护触发器，不改已封存的任务定义 JSON。
    op.execute(
        """CREATE TEMP TABLE _old_caption_link AS SELECT * FROM semantic_caption_dataset_tasks"""
    )
    op.execute("""DROP TABLE semantic_caption_dataset_tasks""")
    op.execute("""CREATE TABLE semantic_caption_dataset_tasks (
        task_id TEXT NOT NULL PRIMARY KEY REFERENCES semantic_caption_tasks(id),
        task_no INTEGER NOT NULL UNIQUE,
        input_version_id TEXT NOT NULL REFERENCES dataset_versions(id),
        output_version_id TEXT UNIQUE REFERENCES dataset_versions(id),
        input_label TEXT NOT NULL,
        output_label TEXT,
        result_mode TEXT NOT NULL DEFAULT 'legacy_clips',
        CHECK (
            (result_mode = 'legacy_clips' AND output_version_id IS NOT NULL
             AND input_version_id <> output_version_id AND output_label IS NOT NULL)
         OR (result_mode = 'annotations' AND output_version_id IS NULL AND output_label IS NULL)
        )
    ) STRICT""")
    op.execute("""INSERT INTO semantic_caption_dataset_tasks
        (task_id, task_no, input_version_id, output_version_id, input_label, output_label,
            result_mode)
    SELECT task_id, task_no, input_version_id, output_version_id, input_label,
        output_label, 'legacy_clips'
    FROM _old_caption_link""")
    op.execute("""CREATE TRIGGER semantic_caption_dataset_tasks_no_update
        BEFORE UPDATE ON semantic_caption_dataset_tasks
    BEGIN SELECT RAISE(ABORT, 'semantic lineage is immutable'); END""")
    op.execute("""CREATE TRIGGER semantic_caption_dataset_tasks_no_delete
        BEFORE DELETE ON semantic_caption_dataset_tasks
    WHEN NOT EXISTS (
        SELECT 1 FROM dataset_versions v WHERE v.id = OLD.input_version_id
          AND NOT EXISTS (SELECT 1 FROM datasets d WHERE d.id = v.dataset_id)
    )
    BEGIN SELECT RAISE(ABORT, 'semantic lineage is immutable'); END""")
    op.execute("""CREATE TRIGGER caption_result_mode BEFORE INSERT ON semantic_caption_dataset_tasks
    WHEN NOT EXISTS (
        SELECT 1 FROM semantic_caption_tasks t WHERE t.id = NEW.task_id
          AND coalesce(json_extract(t.definition_json, '$.result_mode'), 'legacy_clips') =
              NEW.result_mode
          AND (NEW.result_mode = 'legacy_clips' OR EXISTS (
              SELECT 1 FROM dataset_task_outputs o JOIN dataset_snapshots s ON s.id = o.input_id
              WHERE o.task_id = t.id AND o.kind = 'semantic' AND o.dataset_id = s.dataset_id
                AND s.version_id = NEW.input_version_id AND o.state = 'pending'
          ))
    )
    BEGIN SELECT RAISE(ABORT, 'inconsistent caption mode or target'); END""")
    # 从原 JSON 投影，不触发已成功窗口的 UPDATE 禁令。批次任务允许为 NULL。
    op.execute("""ALTER TABLE semantic_caption_windows ADD COLUMN input_item_id TEXT
        GENERATED ALWAYS AS (json_extract(source_json, '$.input_item_id')) VIRTUAL""")
    op.execute(
        """CREATE INDEX caption_window_progress
            ON semantic_caption_windows(task_id, input_item_id, status, position)"""
    )
    op.execute(
        """ALTER TABLE semantic_caption_samples
            ADD COLUMN scope_id TEXT REFERENCES annotation_scopes(id)"""
    )
    op.execute("""CREATE TRIGGER caption_sample_scope BEFORE INSERT ON semantic_caption_samples
    WHEN NOT EXISTS (
        SELECT 1 FROM semantic_caption_dataset_tasks dt
        JOIN dataset_version_items i ON i.dataset_version_id = dt.input_version_id
        WHERE i.id = NEW.input_item_id AND dt.task_id = NEW.task_id AND NEW.status = 'pending'
          AND ((dt.result_mode = 'legacy_clips' AND NEW.scope_id IS NULL)
            OR (dt.result_mode = 'annotations' AND EXISTS (
                SELECT 1 FROM annotation_scopes a JOIN dataset_task_outputs o ON
                    o.dataset_id = a.dataset_id
                JOIN dataset_snapshot_items x ON x.snapshot_id = o.input_id AND x.item_id = i.id
                WHERE a.id = NEW.scope_id AND o.task_id = dt.task_id
                  AND a.recording_id = i.recording_id AND a.reference_stream_id = i.video_stream_id
            )))
    )
    BEGIN SELECT RAISE(ABORT, 'caption sample scope mismatch'); END""")
    op.execute("""CREATE TRIGGER caption_window_sample BEFORE INSERT ON semantic_caption_windows
    WHEN EXISTS (SELECT 1 FROM semantic_caption_dataset_tasks WHERE task_id = NEW.task_id
        AND result_mode = 'annotations')
     AND NOT EXISTS (SELECT 1 FROM semantic_caption_samples
                     s JOIN annotation_scopes a ON a.id=s.scope_id
                     WHERE s.task_id = NEW.task_id AND s.input_item_id = NEW.input_item_id
                       AND json_extract(NEW.input_json,'$.range_start_us') >= a.start_us
                       AND json_extract(NEW.input_json,'$.range_end_us') <= a.end_us
                       AND json_extract(NEW.source_json,'$.scope.start_us') = a.start_us
                       AND json_extract(NEW.source_json,'$.scope.end_us') = a.end_us)
    BEGIN SELECT RAISE(ABORT, 'window outside task'); END""")
    # D. 一个任务每个输入最多提交一次。结果及证据留在任务侧，是否采用以快照为准。
    op.execute("""CREATE TABLE semantic_sample_results (
        task_id TEXT NOT NULL,
        input_item_id TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES semantic_caption_runs(id),
        candidate_set_id TEXT REFERENCES segment_set_revisions(id),
        candidate_overview_id TEXT REFERENCES annotation_revisions(id),
        segment_decision TEXT NOT NULL CHECK (segment_decision IN ('keep','adopt','skip')),
        overview_decision TEXT NOT NULL CHECK (overview_decision IN ('keep','adopt','skip')),
        issues_json TEXT NOT NULL DEFAULT '[]'
            CHECK (json_valid(issues_json) AND json_type(issues_json) = 'array'),
        created_at TEXT NOT NULL,
        PRIMARY KEY (task_id, input_item_id),
        FOREIGN KEY (task_id, input_item_id) REFERENCES semantic_caption_samples(task_id,
            input_item_id),
        CHECK (segment_decision <> 'adopt' OR candidate_set_id IS NOT NULL),
        CHECK (overview_decision <> 'adopt' OR candidate_overview_id IS NOT NULL)
    ) STRICT""")
    op.execute("""CREATE TRIGGER validate_semantic_result BEFORE INSERT ON semantic_sample_results
    WHEN NOT EXISTS (
        SELECT 1 FROM semantic_caption_samples s
        JOIN semantic_caption_tasks t ON t.id = s.task_id
        JOIN semantic_caption_runs r ON r.task_id = t.id AND r.id = t.active_run_id
        JOIN annotation_scopes a ON a.id = s.scope_id
        WHERE t.id = NEW.task_id AND s.input_item_id = NEW.input_item_id AND s.status = 'pending'
          AND r.id = NEW.run_id AND r.status = 'running' AND t.status = 'running' AND
              t.requested_action IS NULL
          AND (NEW.candidate_set_id IS NULL OR EXISTS (
              SELECT 1 FROM segment_set_revisions WHERE id = NEW.candidate_set_id AND
                  scope_id = a.id))
          AND (NEW.candidate_overview_id IS NULL OR EXISTS (
              SELECT 1 FROM annotation_revisions WHERE id = NEW.candidate_overview_id
                AND dataset_id = a.dataset_id AND video_stream_id = a.reference_stream_id
                    AND kind = 'semantic'))
          AND EXISTS (SELECT 1 FROM semantic_caption_windows w
                      WHERE w.task_id = t.id AND w.input_item_id = s.input_item_id)
          AND NOT EXISTS (SELECT 1 FROM semantic_caption_windows w
                          WHERE w.task_id = t.id AND w.input_item_id = s.input_item_id AND
                              w.status <> 'succeeded')
    )
    BEGIN SELECT RAISE(ABORT, 'invalid or stale sample result'); END""")
    op.execute("""CREATE TABLE semantic_result_evidence (
        task_id TEXT NOT NULL,
        input_item_id TEXT NOT NULL,
        evidence_no INTEGER NOT NULL CHECK (evidence_no >= 0),
        window_id TEXT NOT NULL REFERENCES semantic_caption_windows(id),
        normalization_id TEXT NOT NULL REFERENCES caption_normalizations(id),
        source_position INTEGER,
        revision_id TEXT REFERENCES segment_revisions(id),
        reason_code TEXT NOT NULL,
        PRIMARY KEY (task_id, input_item_id, evidence_no),
        FOREIGN KEY (task_id, input_item_id) REFERENCES semantic_sample_results(task_id,
            input_item_id),
        FOREIGN KEY (normalization_id, source_position) REFERENCES
            caption_segments(normalization_id, position),
        CHECK (source_position IS NOT NULL OR revision_id IS NULL)
    ) STRICT""")
    op.execute("""CREATE INDEX evidence_by_revision ON semantic_result_evidence(revision_id)""")
    op.execute("""CREATE TRIGGER validate_semantic_evidence
        BEFORE INSERT ON semantic_result_evidence
    WHEN NOT EXISTS (
        SELECT 1 FROM semantic_caption_windows w
        JOIN semantic_caption_samples s ON s.task_id = w.task_id AND s.input_item_id =
            w.input_item_id
        JOIN semantic_sample_results o ON o.task_id = s.task_id AND o.input_item_id =
            s.input_item_id
        WHERE w.id = NEW.window_id AND w.normalization_id = NEW.normalization_id
          AND w.task_id = NEW.task_id AND w.input_item_id = NEW.input_item_id AND s.status
              = 'pending'
          AND (NEW.revision_id IS NULL OR EXISTS (
              SELECT 1 FROM segment_set_members WHERE set_id = o.candidate_set_id AND
                  revision_id = NEW.revision_id))
    )
    BEGIN SELECT RAISE(ABORT, 'invalid or sealed evidence'); END""")
    op.execute("""CREATE TRIGGER caption_sample_result BEFORE UPDATE ON semantic_caption_samples
    WHEN NEW.scope_id IS NOT OLD.scope_id OR (
        NEW.status = 'completed' AND OLD.scope_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM semantic_sample_results o JOIN semantic_caption_tasks t ON t.id
                = o.task_id
            WHERE o.task_id = OLD.task_id AND o.input_item_id = OLD.input_item_id AND
                o.run_id = t.active_run_id
        )
    )
    BEGIN SELECT RAISE(ABORT, 'sample needs result from active run'); END""")
    op.execute("""CREATE TRIGGER annotation_task_publish BEFORE UPDATE ON semantic_caption_tasks
    WHEN NEW.status = 'completed' AND EXISTS (
        SELECT 1 FROM semantic_caption_dataset_tasks WHERE task_id = NEW.id AND
            result_mode = 'annotations'
    ) AND NOT EXISTS (
        SELECT 1 FROM dataset_task_outputs o JOIN dataset_snapshots b ON b.id = o.input_id
        JOIN dataset_snapshots r ON r.id = o.result_id AND r.version_id = b.version_id
        WHERE o.task_id = NEW.id AND o.state IN ('committed','unchanged','detached')
          AND r.dataset_id = b.dataset_id AND b.dataset_id = o.dataset_id
          AND NOT EXISTS (
              SELECT 1 FROM dataset_snapshot_items x
              LEFT JOIN semantic_caption_samples s ON s.task_id = NEW.id AND
                  s.input_item_id = x.item_id
              LEFT JOIN semantic_sample_results y ON y.task_id = s.task_id AND
                  y.input_item_id = s.input_item_id
              LEFT JOIN dataset_snapshot_items z ON z.snapshot_id = r.id AND z.item_id = x.item_id
              WHERE x.snapshot_id = b.id AND (
                  s.status IS NOT 'completed' OR y.task_id IS NULL OR z.item_id IS NULL
                  OR z.hand_id IS NOT x.hand_id OR z.calibration_id IS NOT x.calibration_id
                  OR z.semantic_id IS NOT CASE WHEN y.overview_decision = 'adopt'
                       THEN y.candidate_overview_id ELSE x.semantic_id END
                  OR z.segment_set_id IS NOT CASE WHEN y.segment_decision = 'adopt'
                       THEN y.candidate_set_id ELSE x.segment_set_id END
              )
          )
    )
    BEGIN SELECT RAISE(ABORT, 'incomplete annotation result'); END""")
    op.execute("""CREATE TRIGGER legacy_clips_only BEFORE INSERT ON semantic_caption_clips
    WHEN NOT EXISTS (
        SELECT 1 FROM semantic_caption_dataset_tasks WHERE task_id = NEW.task_id AND
            result_mode = 'legacy_clips'
    )
    BEGIN SELECT RAISE(ABORT, 'annotation tasks do not create clips'); END""")

    op.execute("DROP TABLE temp._old_caption_link")
    for table in ("semantic_sample_results", "semantic_result_evidence"):
        op.execute(f"""CREATE TRIGGER sealed_update_{table} BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT,'immutable annotation history'); END""")
        op.execute(f"""CREATE TRIGGER sealed_delete_{table} BEFORE DELETE ON {table}
            WHEN EXISTS (SELECT 1 FROM semantic_caption_dataset_tasks t
                JOIN dataset_versions v ON v.id=t.input_version_id
                JOIN datasets d ON d.id=v.dataset_id WHERE t.task_id=OLD.task_id)
            BEGIN SELECT RAISE(ABORT,'immutable annotation history'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve annotation history")
