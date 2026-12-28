"""Keep hand-specific interrupted-result reconciliation out of the generic model journal."""

from typing import Literal

from sqlalchemy import text

from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.model_requests import ModelRequestRepository


class HandModelRequests(ModelRequestRepository):
    def interrupt_run(
        self,
        task_id: str,
        run_id: str,
        code: str,
        *,
        task_type: Literal[
            "hand_annotation", "semantic_annotation", "cleaning"
        ] = "hand_annotation",
    ) -> None:
        super().interrupt_run(task_id, run_id, code, task_type=task_type)
        if task_type != "hand_annotation":
            return
        with self.engine.begin() as c:
            c.execute(
                text("""UPDATE hand_pose_annotations SET status='failed',
                error_code=:code,updated_at=:now WHERE backend='local_grpc'
                AND status IN ('submitting','running','unknown') AND inference_request_id IN (
                  SELECT id FROM model_inference_requests WHERE task_id=:task AND run_id=:run
                  AND status IN ('failed','interrupted'))"""),
                dict(task=task_id, run=run_id, code=code, now=timestamp()),
            )

    def recover_finished_runs(self) -> None:
        with self.engine.connect() as c:
            abandoned = rows(
                c,
                """SELECT DISTINCT r.task_id,r.run_id
                FROM model_inference_requests r JOIN hand_annotation_tasks t ON t.id=r.task_id
                WHERE r.task_type='hand_annotation' AND r.status IN ('queued','running')
                AND (t.status<>'running' OR t.active_run_id<>r.run_id)""",
            )
        for run in abandoned:
            self.interrupt_run(run["task_id"], run["run_id"], "WORKER_INTERRUPTED")
