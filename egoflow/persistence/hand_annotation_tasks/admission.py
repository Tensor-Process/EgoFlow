"""HandAnnotationTaskRepository admission operations; transaction boundaries are owned here."""

from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from egoflow.core.contracts import content_digest
from egoflow.core.tasks import TaskRun
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskCreate,
    HandAnnotationTaskError,
)
from egoflow.operators.hand_pose import HandPoseConfig
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.hand_annotation_tasks import ownership
from egoflow.persistence.versioning import tasks as history_tasks


def replay(engine: Engine, request: HandAnnotationTaskCreate) -> str | None:
    digest = content_digest(
        request.model_dump(mode="json", exclude={"target"} if request.target is None else None)
    )
    with engine.connect() as c:
        found = rows(
            c,
            "SELECT id,request_sha256 FROM hand_annotation_tasks WHERE idempotency_key=:key",
            key=request.idempotency_key,
        )
    if not found:
        return None
    if found[0]["request_sha256"] != digest:
        raise HandAnnotationTaskError("IDEMPOTENCY_CONFLICT", "重复请求的参数不一致")
    return str(found[0]["id"])


def create(
    engine: Engine,
    request: HandAnnotationTaskCreate,
    config: HandPoseConfig,
    members: list[dict[str, Any]],
    *,
    server_instance_id: str | None = None,
) -> TaskRun:
    task_id, run_id, token, now = (str(uuid4()) for _ in range(4))
    now = timestamp()
    with engine.begin() as c:
        c.execute(
            text(
                "UPDATE datasets SET updated_at=updated_at WHERE id IN "
                "(SELECT dataset_id FROM dataset_versions WHERE id=:id)"
            ),
            dict(id=str(request.version_id)),
        )
        v = rows(
            c,
            """SELECT v.*,d.name FROM dataset_versions v JOIN datasets d
            ON d.id=v.dataset_id WHERE v.id=:id AND v.publication_state='published'
            AND d.deleted_at IS NULL""",
            id=str(request.version_id),
        )
        if not v or rows(c, "SELECT id FROM hand_annotation_tasks WHERE status='running'"):
            raise HandAnnotationTaskError("HAND_TASK_BUSY", "版本不可用或已有手部任务进行中")
        actual = rows(
            c,
            "SELECT id FROM dataset_version_items WHERE dataset_version_id=:id ORDER BY position",
            id=str(request.version_id),
        )
        if [m["id"] for m in members] != [m["id"] for m in actual]:
            raise HandAnnotationTaskError("HAND_INPUT_CHANGED", "数据集版本成员已变化")
        c.execute(
            text("""INSERT INTO hand_annotation_tasks
            (id,task_no,version_id,label_snapshot,status,phase,config_json,config_sha256,
            submitted_count,idempotency_key,request_sha256,active_run_id,created_at,updated_at)
            VALUES (:id,(SELECT coalesce(max(task_no),0)+1 FROM hand_annotation_tasks),
            :version,:label,'running','starting',:config,:digest,:total,:key,:request,
            :run,:now,:now)"""),
            dict(
                id=task_id,
                version=str(request.version_id),
                label=f"{v[0]['name']}/V{v[0]['version_no']}",
                config=config.model_dump_json(),
                digest=content_digest(config.model_dump(mode="json")),
                total=len(members),
                key=request.idempotency_key,
                request=content_digest(
                    request.model_dump(
                        mode="json", exclude={"target"} if request.target is None else None
                    )
                ),
                run=run_id,
                now=now,
            ),
        )
        for position, member in enumerate(members):
            c.execute(
                text("""INSERT INTO hand_annotation_task_inputs
                (id,task_id,dataset_item_id,position,sample_name,source_revision_id,
                recording_id,video_stream_id,video_asset_id,video_sha256,calibration_id,
                intrinsics_sha256,status) VALUES (:id,:task,:member,:position,:name,
                :source,:recording,:stream,:asset,:sha,:camera,:intrinsics,'pending')"""),
                dict(
                    id=str(uuid4()),
                    task=task_id,
                    member=member["id"],
                    position=position,
                    name=member["sample_name"],
                    source=member["source_revision_id"],
                    recording=member["recording_id"],
                    stream=member["video_stream_id"],
                    asset=member["video_asset_id"],
                    sha=member["video_sha256"],
                    camera=member["calibration_id"],
                    intrinsics=member["intrinsics_sha256"],
                ),
            )
        c.execute(
            text("""INSERT INTO hand_annotation_task_runs
            (id,task_id,worker_token,status,server_instance_id)
            VALUES (:id,:task,:token,'starting',:server)"""),
            dict(id=run_id, task=task_id, token=token, server=server_instance_id),
        )
        history_tasks.bind(c, task_id, "hand", str(request.version_id), request.target)
    return TaskRun(task_id, run_id, token)


def resume(engine: Engine, task_id: str, *, server_instance_id: str | None = None) -> TaskRun:
    token, run, now = str(uuid4()), str(uuid4()), timestamp()
    with engine.begin() as c:
        t = ownership._task(c, task_id)
        if not ownership.has_local_model(t["config_json"]):
            raise HandAnnotationTaskError(
                "HAND_CONTROL_INVALID", "历史任务无法继续，请新建本地任务"
            )
        if t["status"] != "paused":
            raise HandAnnotationTaskError("HAND_CONTROL_INVALID", "仅已暂停任务可以重启")
        c.execute(
            text("""UPDATE hand_annotation_tasks SET status='running',phase='starting',
            requested_action=NULL,active_run_id=:run,updated_at=:now
            WHERE id=:id"""),
            dict(run=run, now=now, id=task_id),
        )
        c.execute(
            text("""INSERT INTO hand_annotation_task_runs
            (id,task_id,worker_token,status,server_instance_id)
            VALUES (:run,:id,:token,'starting',:server)"""),
            dict(run=run, id=task_id, token=token, server=server_instance_id),
        )
        c.execute(
            text(
                "UPDATE hand_annotation_task_inputs SET status='pending' "
                "WHERE task_id=:id AND status IN ('error','unknown','running')"
            ),
            dict(id=task_id),
        )
    return TaskRun(task_id, run, token)
