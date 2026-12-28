"""Commit, compare and merge commands. All writes run under the caller's writer lock."""

import hashlib
import json
from dataclasses import replace

from sqlalchemy import Connection

from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.versioning.contracts import Confirm, Edits, Merge, Resolutions, Restore
from egoflow.datasets.versioning.merge import Manifest, Result, changes, merge
from egoflow.persistence.common import rows
from egoflow.persistence.versioning import history, plans
from egoflow.persistence.versioning.history import Record
from egoflow.persistence.versioning.manifests import load, revision, seal


def commit(c: Connection, dataset: str, spec: Edits | Restore) -> Record:
    signature = hashlib.sha256(json.dumps(spec.model_dump(), sort_keys=True).encode()).hexdigest()
    replay = rows(
        c,
        "SELECT * FROM dataset_snapshots WHERE dataset_id=:d AND request_id=:key",
        d=dataset,
        key=spec.request_id,
    )
    if replay:
        if replay[0]["request_sha256"] != signature:
            raise GalleryError("REQUEST_CONFLICT", "提交编号已被使用")
        return {"id": replay[0]["id"]}
    if rows(
        c,
        "SELECT 1 FROM annotation_edit_receipts WHERE dataset_id=:d AND request_id=:k",
        d=dataset,
        k=spec.request_id,
    ):
        raise GalleryError("REQUEST_CONFLICT", "提交编号已被使用")
    history.branch(c, dataset, spec)
    original = history.snapshot(c, dataset, spec.snapshot_id)
    version = original["version_id"]
    before = load(c, spec.snapshot_id)
    source = None
    if isinstance(spec, Restore):
        source = spec.from_snapshot_id
        version = history.snapshot(c, dataset, source)["version_id"]
        after = load(c, source)
        operation = "restore"
    else:
        after = before.copy()
        descriptions = {
            r["id"]: r["description"]
            for r in rows(
                c,
                """SELECT a.id,a.description
            FROM annotation_revisions a JOIN dataset_snapshot_items x ON x.semantic_id=a.id
            WHERE x.snapshot_id=:id""",
                id=spec.snapshot_id,
            )
        }
        for key, value in spec.descriptions.items():
            if key not in before:
                raise ValueError("快照中不存在指定的样本")
            item = before[key]
            if item.semantic and descriptions[item.semantic] == value:
                continue
            rid = revision(
                c,
                dataset,
                item.source_stream or key,
                "semantic",
                description=value,
                parent=item.semantic,
            )
            after[key] = replace(item, semantic=rid)
        operation = "edit"
    if before == after:
        raise GalleryError("NO_CHANGE", "样本和标注均未变化")
    sid = seal(
        c,
        dataset,
        version,
        after,
        [spec.snapshot_id],
        operation,
        spec.message,
        source=source,
        request_id=spec.request_id,
        request_sha256=signature,
    )
    history.advance(c, dataset, spec, sid)
    return {"id": sid}


def diff(before: Manifest, after: Manifest) -> list[Record]:
    return [
        {
            "stream": key,
            "changes": fields,
            "name": (after[key] if key in after else before[key]).name,
        }
        for key in dict.fromkeys([*before, *after])
        if (fields := changes(before.get(key), after.get(key)))
    ]


def compare(c: Connection, dataset: str, left: str, right: str) -> list[Record]:
    for sid in (left, right):
        history.snapshot(c, dataset, sid)
    return diff(load(c, left), load(c, right))


def evaluate(c: Connection, plan: Record) -> tuple[Merge, Manifest, Result]:
    spec = Merge.model_validate_json(plan["spec"])
    dataset = plan["dataset_id"]
    before = load(c, spec.snapshot_id)
    base = load(c, plan["base_id"]) if plan["base_id"] else {}
    result = merge(
        base,
        before,
        load(c, spec.source_id),
        spec,
        json.loads(plan["choices"]),
        plans.cameras(c, dataset),
    )
    if len({bool(sample.source_stream) for sample in result.samples.values()}) > 1:
        raise ValueError("合并不能混合 Episode 和动作样本，请先选择相同粒度")
    return spec, before, result


def preview(c: Connection, plan: Record, update: Resolutions | None = None) -> Record:
    if update:
        history.branch(c, plan["dataset_id"], Merge.model_validate_json(plan["spec"]))
        plan = plans.save(c, plan, update)
    spec, before, result = evaluate(c, plan)
    choices = json.loads(plan["choices"])
    if choices.keys() - result.conflicts.keys():
        raise ValueError("冲突选项已变化，请重新选择")
    return dict(
        plan,
        spec=spec.model_dump(),
        choices=choices,
        conflicts=result.conflicts,
        changes=diff(before, result.samples),
        count=len(result.samples),
        previous_count=len(before),
    )


def confirm(c: Connection, plan: Record, command: Confirm) -> Record:
    if plan["result_id"]:
        return {"id": plan["result_id"]}
    plans.check(plan, command.revision)
    dataset = plan["dataset_id"]
    spec = Merge.model_validate_json(plan["spec"])
    history.branch(c, dataset, spec)
    _, before, result = evaluate(c, plan)
    if result.conflicts.keys() != json.loads(plan["choices"]).keys():
        raise GalleryError("UNRESOLVED", "请先解决所有冲突")
    version = history.snapshot(c, dataset, spec.snapshot_id)["version_id"]
    items = result.samples
    if before.keys() != items.keys():
        version, items = history.materialize(c, dataset, version, items)
    parents = [spec.snapshot_id]
    source: str | None = spec.source_id
    if spec.scope == "full":
        parents.append(spec.source_id)
        source = None
    elif before == items:
        raise GalleryError("NO_CHANGE", "所选范围没有变化")
    sid = seal(
        c, dataset, version, items, parents, "merge_" + spec.scope, command.message, source=source
    )
    history.advance(c, dataset, spec, sid)
    plans.finish(c, plan, sid)
    return {"id": sid}
