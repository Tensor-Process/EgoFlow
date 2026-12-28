"""Materialize a projected timeline only on an explicit branch command."""

from dataclasses import replace
from uuid import uuid4

from sqlalchemy import Connection

from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.model import AnnotationState, EpisodeFork
from egoflow.datasets.annotations.timeline import apply_patch
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.versioning.contracts import BranchCreate
from egoflow.persistence.annotations.projection import entries, project
from egoflow.persistence.annotations.storage import resolve_scope, scope_id, store_set
from egoflow.persistence.common import rows
from egoflow.persistence.versioning import history, manifests
from egoflow.persistence.versioning.history import Record


def fork_episodes(c: Connection, dataset: str, sid: str, cmd: EpisodeFork) -> Record:
    history.snapshot(c, dataset, sid)
    digest = content_digest([sid, cmd.model_dump(mode="json")])
    prior = rows(
        c,
        """SELECT s.request_sha256,b.id,s.id AS head_id FROM dataset_snapshots s
        LEFT JOIN dataset_branches b ON b.head_id=s.id AND b.name=:name
        WHERE s.dataset_id=:d AND s.request_id=:key""",
        d=dataset,
        key=cmd.request_id,
        name=cmd.name,
    )
    if prior:
        saved = prior[0]
        if saved["request_sha256"] != digest or not saved["id"]:
            raise GalleryError("REQUEST_CONFLICT", "请求已提交，请检查分支历史")
        return {"id": saved["id"], "head_id": saved["head_id"]}

    episodes = project(c, dataset, entries(c, dataset, sid))
    parents = {e.source.snapshot for e in episodes}
    if len(parents) != 1 or any(e.projected is None for e in episodes):
        raise ValueError("请从单一来源的动作快照创建长程任务分支")
    if not any(e.source.item == cmd.item_id for e in episodes):
        raise ValueError("该动作快照不含所选 Episode")
    root = parents.pop()
    version = history.snapshot(c, dataset, root)["version_id"]
    source = manifests.load(c, root)
    items = {}
    for entry in episodes:
        ref = entry.source
        member = source[ref.stream]
        scope = resolve_scope(c, ref.item, ref.segment_set)
        segments = entry.projected or ()
        if ref.item == cmd.item_id:
            state = AnnotationState(
                scope=scope,
                semantic_id=member.semantic,
                description=ref.instruction,
                segment_set_id=None,
                segments=segments,
            )
            plan = apply_patch(state, cmd, lambda: str(uuid4()))
            segments = plan.segments
            if plan.description != state.description:
                semantic = manifests.revision(
                    c,
                    dataset,
                    ref.stream,
                    "semantic",
                    description=plan.description,
                    parent=member.semantic,
                )
                member = replace(member, semantic=semantic)

        # Independent branches may import the same clip repeatedly. Each new scope
        # selection gets fresh segment identities, with the source pinned on the snapshot.
        imported = [
            s.model_copy(
                update={
                    "segment_id": str(uuid4()),
                    "revision_id": str(uuid4()),
                    "origin": "human" if s.origin == "human" else "import",
                }
            )
            for s in segments
        ]
        z = store_set(
            c,
            scope_id(c, dataset, scope),
            scope.duration_us,
            member.segments,
            imported,
            actor="local:editor",
            policy="episode-import/1",
        )
        items[ref.stream] = replace(member, segments=z)
    if len(items) != len(episodes):
        raise ValueError("来源视频重复，无法保存唯一的长程任务")
    if len(items) != len(source):
        version, items = history.materialize(c, dataset, version, items)
    head = manifests.seal(
        c,
        dataset,
        version,
        items,
        [root],
        "edit",
        "从动作快照还原长程任务与区间",
        source=sid,
        request_id=cmd.request_id,
        request_sha256=digest,
    )
    return history.create_branch(c, dataset, BranchCreate(snapshot_id=head, name=cmd.name))
