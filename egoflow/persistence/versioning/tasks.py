"""Pin a task's input at admission and attach successful output in the settlement transaction."""

from dataclasses import replace
from typing import Literal

from sqlalchemy import Connection, text

from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.versioning.contracts import BranchCreate, Target
from egoflow.datasets.versioning.merge import Manifest
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.semantic_caption_tasks.inheritance import select_layers
from egoflow.persistence.versioning import history
from egoflow.persistence.versioning.manifests import derive, load, revision, seal


def bind(
    c: Connection, task: str, kind: str, version: str, target: Target | BranchCreate | None
) -> None:
    # Admission also runs when upgrading older catalogs, before action_id exists.
    first = rows(
        c,
        "SELECT * FROM dataset_version_items WHERE dataset_version_id=:v ORDER BY position LIMIT 1",
        v=version,
    )
    if first and first[0].get("action_id"):
        raise GalleryError("ACTION_SAMPLE", "整段视频任务请从来源 Episode 快照启动")
    if isinstance(target, BranchCreate):
        dataset = history.one(c, "SELECT dataset_id FROM dataset_versions WHERE id=:v", v=version)[
            "dataset_id"
        ]
        created = history.create_branch(c, dataset, target)
        target = Target(snapshot_id=target.snapshot_id, branch_id=created["id"], revision=0)
    if target is None:
        # Legacy clients supply a physical version only. Never move a branch from a
        # different sample set. A detached result is recoverable via create_branch.
        matches = rows(
            c,
            """SELECT s.id AS snapshot_id,b.id AS branch_id,b.revision,b.head_id
          FROM dataset_snapshots s JOIN dataset_branches b ON b.dataset_id=s.dataset_id
          AND b.name='main' WHERE s.version_id=:v ORDER BY s.id=b.head_id
            DESC,s.snapshot_no LIMIT 1""",
            v=version,
        )
        if not matches:
            return
        row = matches[0]
        target = Target(
            branch_id=row["branch_id"], snapshot_id=row["snapshot_id"], revision=row["revision"]
        )
    else:
        row = history.one(c, "SELECT dataset_id FROM dataset_versions WHERE id=:v", v=version)
        history.branch(c, row["dataset_id"], target)
    pinned = history.one(c, "SELECT * FROM dataset_snapshots WHERE id=:id", id=target.snapshot_id)
    if pinned["version_id"] != version:
        raise GalleryError("INPUT_MISMATCH", "任务样本集与输入快照不一致")
    c.execute(
        text("""INSERT INTO dataset_task_outputs
      (task_id,kind,dataset_id,branch_id,input_id,revision,created_at)
      VALUES (:task,:kind,:dataset,:branch_id,:snapshot_id,:revision,:now)"""),
        dict(
            target.model_dump(), task=task, kind=kind, dataset=pinned["dataset_id"], now=timestamp()
        ),
    )


def _select_annotations(c: Connection, task: str, base: str, items: Manifest) -> None:
    for r in c.execute(
        text("""SELECT x.video_stream_id, r.*
        FROM semantic_sample_results r JOIN dataset_snapshot_items x
          ON x.snapshot_id=:base AND x.item_id=r.input_item_id WHERE r.task_id=:task"""),
        dict(task=task, base=base),
    ):
        sample = items[r.video_stream_id]
        items[r.video_stream_id] = replace(
            sample,
            semantic=r.candidate_overview_id if r.overview_decision == "adopt" else sample.semantic,
            segments=r.candidate_set_id if r.segment_decision == "adopt" else sample.segments,
        )


def _select_hands(c: Connection, task: str, base: str, dataset: str, items: Manifest) -> None:
    for r in c.execute(
        text("""SELECT i.video_stream_id,i.normalization_id,i.calibration_id,
        h.normalization_id AS original FROM hand_annotation_task_inputs i
        JOIN dataset_snapshot_items x ON x.snapshot_id=:base AND x.item_id=i.dataset_item_id
        LEFT JOIN annotation_revisions h ON h.id=x.hand_id
        WHERE i.task_id=:task AND i.status='succeeded' AND i.has_predictions=1"""),
        dict(task=task, base=base),
    ):
        if r.normalization_id == r.original:
            continue
        key = r.video_stream_id
        hand = revision(c, dataset, key, "hand", normal=r.normalization_id, camera=r.calibration_id)
        items[key] = replace(items[key], hand=hand, calibration=r.calibration_id)


Output = Literal["annotations", "hand", "cleaning", "legacy_clips"]
_LABELS = {
    "cleaning": "数据清洗",
    "legacy_clips": "语义切片",
    "hand": "手部标注",
    "annotations": "语义标注",
}


def complete(c: Connection, task: str, *, output: Output, version: str | None = None) -> None:
    found = rows(
        c, "SELECT * FROM dataset_task_outputs WHERE task_id=:id AND state='pending'", id=task
    )
    if not found:
        return
    t = found[0]
    dataset, base = t["dataset_id"], t["input_id"]
    target = Target(branch_id=t["branch_id"], snapshot_id=base, revision=t["revision"])
    previous = load(c, base)
    expected = "semantic" if output in ("annotations", "legacy_clips") else output
    if t["kind"] != expected:
        raise ValueError("task output does not match its pinned operation")
    if output in ("annotations", "hand"):
        version = history.snapshot(c, dataset, base)["version_id"]
        items = previous.copy()
        if output == "annotations":
            _select_annotations(c, task, base, items)
        else:
            _select_hands(c, task, base, dataset, items)
    else:
        if version is None:
            raise ValueError("missing result sample set")
        items = derive(c, dataset, version, previous)
        if output == "legacy_clips":
            select_layers(c, task, items)
    sid = base
    state = "unchanged"
    if items != previous:
        sid = seal(c, dataset, version, items, [base], t["kind"], _LABELS[output])
        try:
            history.advance(c, dataset, target, sid)
            state = "committed"
        except GalleryError as error:
            if error.code != "HEAD_MOVED":
                raise
            state = "detached"
    c.execute(
        text("UPDATE dataset_task_outputs SET state=:state,result_id=:sid WHERE task_id=:task"),
        dict(state=state, sid=sid, task=task),
    )
