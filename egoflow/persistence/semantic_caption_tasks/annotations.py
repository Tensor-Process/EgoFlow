"""Run-fenced reads and atomic per-sample caption proposal publication."""

import json
from collections.abc import Iterator
from dataclasses import asdict

from sqlalchemy import Connection, Engine, text

from egoflow.core.captioning import CaptionNormalization
from egoflow.core.tasks import TaskRun
from egoflow.datasets.annotations.assembly import POLICY, CaptionInput, Proposal, Window
from egoflow.datasets.annotations.model import AnnotationScope, AnnotationState
from egoflow.persistence.annotations.storage import selected, store_set
from egoflow.persistence.common import acquire_writer, rows, timestamp
from egoflow.persistence.versioning import manifests


def _read(c: Connection, task: str, item: str) -> CaptionInput:
    row = c.execute(
        text("""SELECT s.scope_id,a.recording_id,a.source_revision_id,a.episode_id,
        a.reference_stream_id,a.start_us,a.end_us,t.definition_json,x.semantic_id,x.segment_set_id,
        h.description, z.policy_version,
        EXISTS(SELECT 1 FROM dataset_snapshot_items updated
            JOIN dataset_snapshots e ON e.id=updated.snapshot_id AND e.operation='edit'
            JOIN dataset_snapshot_parents p ON p.snapshot_id=e.id AND p.position=0
            JOIN dataset_snapshot_items prev ON prev.snapshot_id=p.parent_id
              AND prev.video_stream_id=updated.video_stream_id
            WHERE updated.semantic_id=x.semantic_id AND updated.semantic_id IS NOT prev.semantic_id)
            AS protected
        FROM semantic_caption_samples s JOIN annotation_scopes a ON a.id=s.scope_id
        JOIN semantic_caption_tasks t ON t.id=s.task_id
        JOIN dataset_task_outputs o ON o.task_id=t.id
        JOIN dataset_snapshot_items x ON x.snapshot_id=o.input_id AND x.item_id=s.input_item_id
        LEFT JOIN annotation_revisions h ON h.id=x.semantic_id
        LEFT JOIN segment_set_revisions z ON z.id=x.segment_set_id
        WHERE s.task_id=:task AND s.input_item_id=:item"""),
        dict(task=task, item=item),
    ).one()
    scope = AnnotationScope(
        recording_id=row.recording_id,
        source_revision_id=row.source_revision_id,
        episode_id=row.episode_id,
        reference_stream_id=row.reference_stream_id,
        start_us=row.start_us,
        end_us=row.end_us,
    )
    base = AnnotationState(
        scope=scope,
        semantic_id=row.semantic_id,
        description=row.description,
        segment_set_id=row.segment_set_id,
        segments=selected(c, row.segment_set_id),
    )
    windows = tuple(
        Window(
            w.id,
            w.normalization_id,
            w.a,
            w.b,
            CaptionNormalization.model_validate_json(w.result_json),
            task=w.task,
        )
        for w in c.execute(
            text("""SELECT w.id,w.normalization_id,n.result_json,
              json_extract(w.input_json,'$.task') AS task,
              json_extract(w.input_json,'$.range_start_us') AS a,
              json_extract(w.input_json,'$.range_end_us') AS b
            FROM semantic_caption_windows w JOIN caption_normalizations n ON n.id=w.normalization_id
            WHERE w.task_id=:task AND w.input_item_id=:item AND w.status='succeeded'
            ORDER BY w.position"""),
            dict(task=task, item=item),
        )
    )
    return CaptionInput(
        item,
        row.scope_id,
        base,
        bool(row.protected),
        tuple(json.loads(row.definition_json)["layers"]),
        windows,
        previous_policy=row.policy_version,
    )


class CaptionResults:
    def __init__(self, engine: Engine):
        self.engine = engine

    def ready(self, run: TaskRun, item: str | None) -> Iterator[CaptionInput]:
        # A recovery sweep covers a crash between finish_window and save_result.
        predicate = "AND s.input_item_id=:item" if item is not None else ""
        with self.engine.connect() as c:
            pending = rows(
                c,
                f"""SELECT s.input_item_id FROM semantic_caption_samples s
              JOIN semantic_caption_tasks t ON t.id=s.task_id
              WHERE s.task_id=:task AND s.status='pending' AND t.active_run_id=:run
                AND t.requested_action IS NULL AND t.status='running' {predicate}
                AND NOT EXISTS(SELECT 1 FROM semantic_caption_windows w
                    WHERE w.task_id=s.task_id AND w.input_item_id=s.input_item_id
                      AND w.status<>'succeeded')
                AND EXISTS(SELECT 1 FROM semantic_caption_windows w
                    WHERE w.task_id=s.task_id AND w.input_item_id=s.input_item_id)""",
                task=run.task_id,
                run=run.run_id,
                item=item,
            )
        for member in pending:
            with self.engine.connect() as c:
                sample = _read(c, run.task_id, member["input_item_id"])
            yield sample

    def save_result(self, run: TaskRun, sample: CaptionInput, proposal: Proposal) -> None:
        params = dict(task=run.task_id, item=sample.item_id, run=run.run_id)
        with self.engine.begin() as c:
            acquire_writer(c)
            owner = c.scalar(
                text("""SELECT o.dataset_id FROM semantic_caption_tasks t
                JOIN semantic_caption_samples s ON s.task_id=t.id
                JOIN dataset_task_outputs o ON o.task_id=t.id
                WHERE t.id=:task AND t.active_run_id=:run AND t.status='running'
                  AND t.requested_action IS NULL AND s.input_item_id=:item
                  AND s.status='pending'"""),
                params,
            )
            if not owner:
                return
            base = sample.base
            z = None
            if proposal.segments:
                if proposal.segments == base.segments:
                    z = base.segment_set_id
                else:
                    z = store_set(
                        c,
                        sample.scope_id,
                        base.scope.duration_us,
                        base.segment_set_id,
                        proposal.segments,
                        actor="model:egocaptioner",
                        policy=POLICY,
                    )
            overview = None
            if proposal.overview:
                overview = (
                    base.semantic_id
                    if proposal.overview == base.description
                    else manifests.revision(
                        c,
                        owner,
                        base.scope.reference_stream_id,
                        "semantic",
                        description=proposal.overview,
                        parent=base.semantic_id,
                    )
                )
            c.execute(
                text("""INSERT INTO semantic_sample_results(task_id,input_item_id,run_id,
                candidate_set_id,candidate_overview_id,segment_decision,overview_decision,issues_json,created_at)
                VALUES (:task,:item,:run,:z,:h,:sd,:od,:issues,:now)"""),
                dict(
                    params,
                    z=z,
                    h=overview,
                    sd=proposal.segment_decision,
                    od=proposal.overview_decision,
                    issues=json.dumps(proposal.issues),
                    now=timestamp(),
                ),
            )
            if proposal.evidence:
                c.execute(
                    text("""INSERT INTO semantic_result_evidence(task_id,input_item_id,evidence_no,
                    window_id,normalization_id,source_position,revision_id,reason_code)
                    VALUES (:task,:item,:pos,:window_id,:normalization_id,
                            :source_position,:revision_id,:reason_code)"""),
                    [dict(asdict(e), pos=i, **params) for i, e in enumerate(proposal.evidence)],
                )
            c.execute(
                text("""UPDATE semantic_caption_samples SET status='completed'
                WHERE task_id=:task AND input_item_id=:item"""),
                params,
            )
