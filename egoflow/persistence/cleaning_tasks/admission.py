"""CleaningTaskRepository admission operations; transaction boundaries are owned here."""

import json
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from sqlalchemy import Engine, text

from egoflow.core.contracts import content_digest
from egoflow.core.tasks import TaskRun
from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskCreate,
    CleaningTaskError,
)
from egoflow.operators.cleaning import POLICY_VERSION, CleaningConfig
from egoflow.persistence.cleaning_tasks import execution, ownership
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.versioning import tasks as history_tasks


def replay(engine: Engine, request: CleaningTaskCreate) -> str | None:
    with engine.connect() as c:
        found = rows(
            c,
            "SELECT id,request_sha256 FROM cleaning_tasks WHERE idempotency_key=:key",
            key=request.idempotency_key,
        )
    if not found:
        return None
    if found[0]["request_sha256"] != content_digest(
        request.model_dump(mode="json", exclude={"target"} if request.target is None else None)
    ):
        raise CleaningTaskError("IDEMPOTENCY_CONFLICT", "该提交标识已用于其他请求")
    return str(found[0]["id"])


def create(
    engine: Engine, request: CleaningTaskCreate, *, server_instance_id: str | None = None
) -> TaskRun:
    config, now = CleaningConfig(), timestamp()
    task_id, batch_id = str(uuid4()), str(uuid4())
    config_json = config.model_dump(mode="json")
    with engine.begin() as c:
        ownership.writer(c)
        if rows(c, "SELECT id FROM cleaning_tasks WHERE status='running'"):
            raise CleaningTaskError("CLEANING_WORKER_BUSY", "已有清洗任务进行中")
        found = rows(
            c,
            """SELECT v.*,d.name FROM dataset_versions v JOIN datasets d ON d.id=v.dataset_id
            WHERE v.id=:id AND d.deleted_at IS NULL AND v.publication_state='published' """,
            id=str(request.input_version_id),
        )
        if not found:
            raise CleaningTaskError("INPUT_UNAVAILABLE", "请选择已发布且非空的清洗前版本")
        source = found[0]
        members = rows(
            c,
            """SELECT i.*,s.asset_id,a.sha256,a.uri FROM dataset_version_items i
            JOIN streams s ON s.id=i.video_stream_id JOIN assets a ON a.id=s.asset_id
            WHERE i.dataset_version_id=:id ORDER BY i.position,i.id""",
            id=source["id"],
        )
        if not members:
            raise CleaningTaskError("EMPTY_INPUT", "空数据不支持清洗")
        if request.output.mode == "new":
            target_id = str(uuid4())
            version = rows(
                c,
                "SELECT max(version_no)+1 AS n FROM dataset_versions WHERE dataset_id=:id",
                id=source["dataset_id"],
            )[0]["n"]
            c.execute(
                text("""INSERT INTO dataset_versions(id,dataset_id,version_no,created_at,
                origin_kind,publication_state,source_version_id,stage)
                VALUES
                (:id,:dataset,:version,:now,'cleaning','building',:source,'cleaning')"""),
                dict(
                    id=target_id,
                    dataset=source["dataset_id"],
                    version=version,
                    now=now,
                    source=source["id"],
                ),
            )
        else:
            target_id = str(request.output.version_id)
            targets = rows(
                c,
                """SELECT * FROM dataset_versions v WHERE id=:id
                AND dataset_id=:dataset AND id<>:source AND publication_state='draft'
                AND NOT EXISTS(SELECT 1 FROM dataset_version_items WHERE
                dataset_version_id=v.id)
                AND NOT EXISTS(SELECT 1 FROM cleaning_tasks WHERE output_version_id=v.id)""",
                id=target_id,
                dataset=source["dataset_id"],
                source=source["id"],
            )
            if not targets:
                raise CleaningTaskError(
                    "OUTPUT_UNAVAILABLE", "清洗后版本必须是同一数据集下未占用的空白版本"
                )
            version = targets[0]["version_no"]
            c.execute(
                text("""UPDATE dataset_versions SET
origin_kind='cleaning',publication_state='building',
                import_status=NULL,imported_at=NULL,
                directory_uri=NULL,source_version_id=:source,
                stage='cleaning',error_code=NULL,error_detail=NULL WHERE id=:id"""),
                dict(id=target_id, source=source["id"]),
            )
        c.execute(
            text("""INSERT INTO
cleaning_batches(id,root_path,config_json,config_sha256,policy_version,created_at,status,total)
            VALUES (:id,:root,:config,:sha,:policy,:now,'queued',:total)"""),
            dict(
                id=batch_id,
                root="dataset-version:" + source["id"],
                config=json.dumps(config_json),
                sha=content_digest(config_json),
                policy=POLICY_VERSION,
                now=now,
                total=len(members),
            ),
        )
        no = rows(c, "SELECT coalesce(max(task_no),0)+1 AS n FROM cleaning_tasks")[0]["n"]
        c.execute(
            text("""INSERT INTO
cleaning_tasks(id,task_no,input_version_id,output_version_id,batch_id,
            status,phase,input_fingerprint,policy_version,config_json,
            config_sha256,input_label_snapshot,
            output_label_snapshot,submitted_count,idempotency_key,
            request_sha256,created_at,updated_at)
            VALUES
            (:id,:no,:source,:target,:batch,'running','preparing',
            :fingerprint,:policy,:config,:sha,
            :input_label,:output_label,:total,:key,:request_sha,:now,:now)"""),
            dict(
                id=task_id,
                no=no,
                source=source["id"],
                target=target_id,
                batch=batch_id,
                fingerprint=content_digest(
                    {
                        "members": json.loads(json.dumps(members)),
                        "config": config_json,
                        "policy": POLICY_VERSION,
                    }
                ),
                policy=POLICY_VERSION,
                config=json.dumps(config_json),
                sha=content_digest(config_json),
                input_label=f"{source['name']} / V{source['version_no']}",
                output_label=f"{source['name']} / V{version}",
                total=len(members),
                key=request.idempotency_key,
                request_sha=content_digest(
                    request.model_dump(
                        mode="json", exclude={"target"} if request.target is None else None
                    )
                ),
                now=now,
            ),
        )
        for position, m in enumerate(members):
            item_id = str(uuid4())
            uri = urlsplit(m["uri"])
            if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
                raise CleaningTaskError("INPUT_NOT_LOCAL", "本地清洗仅支持本地视频文件")
            path = Path(unquote(uri.path))
            c.execute(
                text("""INSERT INTO
cleaning_items(id,batch_id,position,path,relative_path,adapter,status,attempts,sha256)
                VALUES (:id,:batch,:position,:path,:name,'egodex','pending',0,:sha)"""),
                dict(
                    id=item_id,
                    batch=batch_id,
                    position=position,
                    path=str(path),
                    name=m["sample_name"],
                    sha=m["sha256"],
                ),
            )
            c.execute(
                text("""INSERT INTO
cleaning_task_inputs(id,task_id,input_dataset_item_id,cleaning_item_id,
                position,source_revision_id,recording_id,video_stream_id,
                source_video_asset_id,expected_video_sha256,sample_name,created_at)
                VALUES
                (:id,:task,:member,:item,:position,:source,:recording,
                :stream,:asset,:sha,:name,:now)"""),
                dict(
                    id=str(uuid4()),
                    task=task_id,
                    member=m["id"],
                    item=item_id,
                    position=position,
                    source=m["source_revision_id"],
                    recording=m["recording_id"],
                    stream=m["video_stream_id"],
                    asset=m["asset_id"],
                    sha=m["sha256"],
                    name=m["sample_name"],
                    now=now,
                ),
            )
        history_tasks.bind(c, task_id, "cleaning", str(request.input_version_id), request.target)
        run = execution._new_run(c, task_id, now, server_instance_id)
    return run


def resume(engine: Engine, task: str, *, server_instance_id: str | None = None) -> TaskRun:
    with engine.begin() as c:
        ownership.writer(c)
        if rows(c, "SELECT id FROM cleaning_tasks WHERE status='running'"):
            raise CleaningTaskError("CLEANING_WORKER_BUSY", "已有清洗任务进行中")
        found = rows(
            c, "SELECT batch_id FROM cleaning_tasks WHERE id=:id AND status='paused'", id=task
        )
        if not found:
            raise CleaningTaskError("TASK_CONFLICT", "只有已暂停的任务可以重启")
        return execution._new_run(c, task, timestamp(), server_instance_id)
