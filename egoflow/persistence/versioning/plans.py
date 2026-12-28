"""Durable merge previews. Inputs never follow a moving branch."""

import json
from uuid import uuid4

from sqlalchemy import Connection, text

from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.versioning.contracts import Merge, Resolutions
from egoflow.datasets.versioning.merge import merge_base
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.versioning.history import Record, branch, graph, one, snapshot


def get(c: Connection, dataset: str, pid: str) -> Record:
    return one(
        c, "SELECT * FROM dataset_merge_plans WHERE dataset_id=:d AND id=:id", d=dataset, id=pid
    )


def create(c: Connection, dataset: str, spec: Merge) -> Record:
    found = rows(
        c,
        "SELECT * FROM dataset_merge_plans WHERE dataset_id=:d AND request_id=:key",
        d=dataset,
        key=spec.request_id,
    )
    if found:
        if Merge.model_validate_json(found[0]["spec"]) != spec:
            raise GalleryError("REQUEST_CONFLICT", "请求编号已被使用")
        return found[0]
    plan = draft(c, dataset, spec)
    pid = plan["id"]
    base = plan["base_id"]
    c.execute(
        text("""INSERT INTO dataset_merge_plans
        (id,dataset_id,request_id,spec,base_id,created_at)
        VALUES (:id,:d,:key,:spec,:base,:now)"""),
        dict(
            id=pid,
            d=dataset,
            key=spec.request_id,
            spec=spec.model_dump_json(),
            base=base,
            now=timestamp(),
        ),
    )
    return get(c, dataset, pid)


def draft(c: Connection, dataset: str, spec: Merge) -> Record:
    branch(c, dataset, spec)
    snapshot(c, dataset, spec.source_id)
    pid = str(uuid4())
    base = (
        None
        if spec.scope == "samples"
        else merge_base(graph(c, dataset), spec.snapshot_id, spec.source_id)
    )
    return dict(
        id=pid,
        dataset_id=dataset,
        request_id=spec.request_id,
        base_id=base,
        choices="{}",
        spec=spec.model_dump_json(),
        revision=0,
        result_id=None,
        cancelled=0,
        created_at=timestamp(),
    )


def check(plan: Record, revision: int) -> None:
    if plan["cancelled"] or plan["result_id"] or plan["revision"] != revision:
        raise GalleryError("PLAN_CHANGED", "合并计划已更新或关闭，请刷新页面")


def save(c: Connection, plan: Record, resolutions: Resolutions) -> Record:
    check(plan, resolutions.revision)
    c.execute(
        text("""UPDATE dataset_merge_plans SET choices=:choices,revision=revision+1
        WHERE id=:id"""),
        dict(choices=json.dumps(resolutions.choices), id=plan["id"]),
    )
    return get(c, plan["dataset_id"], plan["id"])


def finish(c: Connection, plan: Record, result_id: str | None) -> None:
    c.execute(
        text("""UPDATE dataset_merge_plans SET result_id=:sid,cancelled=:cancel,revision=revision+1
        WHERE id=:id"""),
        dict(id=plan["id"], sid=result_id, cancel=result_id is None),
    )


def cameras(c: Connection, dataset: str) -> dict[str, str]:
    return {
        row.id: row.calibration_id
        for row in c.execute(
            text("""SELECT id,calibration_id FROM annotation_revisions
                WHERE dataset_id=:d AND kind='hand'"""),
            dict(d=dataset),
        )
    }
