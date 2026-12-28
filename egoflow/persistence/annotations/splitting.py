"""Store immutable range bindings and advance exactly one dataset branch."""

import json
from uuid import uuid4

from pydantic import JsonValue
from sqlalchemy import Connection, Engine, text

from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.splitting import (
    Action,
    FrameSource,
    Plan,
    RemoveActions,
    Result,
    Source,
    Split,
)
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.versioning.contracts import BranchCreate, Target
from egoflow.datasets.versioning.merge import Manifest, Sample
from egoflow.persistence.annotation_assets import get_asset
from egoflow.persistence.annotations.layers import snapshot_layers
from egoflow.persistence.annotations.storage import selected
from egoflow.persistence.common import acquire_writer, rows, timestamp
from egoflow.persistence.versioning import history, manifests


def _replay(c: Connection, dataset: str, command: Split | RemoveActions) -> Result | None:
    args = dict(d=dataset, k=command.request_id)
    found = rows(
        c,
        """SELECT s.id,s.request_sha256,v.total_count,b.branch_id
      FROM dataset_snapshots s JOIN dataset_versions v ON v.id=s.version_id
      LEFT JOIN action_splits b ON b.snapshot_id=s.id
      WHERE s.dataset_id=:d AND s.request_id=:k""",
        **args,
    )
    if found and found[0]["request_sha256"] == content_digest(command.model_dump(mode="json")):
        r = found[0]
        return Result(snapshot_id=r["id"], branch_id=r["branch_id"], sample_count=r["total_count"])
    if found or c.scalar(
        text("SELECT 1 FROM annotation_edit_receipts WHERE dataset_id=:d AND request_id=:k"), args
    ):
        raise GalleryError("REQUEST_CONFLICT", "提交编号已被使用")
    return None


def _finish(
    c: Connection,
    dataset: str,
    command: Split | RemoveActions,
    target: Target,
    version: str,
    members: Manifest,
) -> Result:
    sid = manifests.seal(
        c,
        dataset,
        version,
        members,
        [target.snapshot_id],
        "split" if isinstance(command, Split) else "remove_actions",
        command.message,
        request_id=command.request_id,
        request_sha256=content_digest(command.model_dump(mode="json")),
    )
    history.advance(c, dataset, target, sid)
    c.execute(
        text("""INSERT INTO action_splits(snapshot_id,dataset_id,branch_id,spec)
        VALUES(:s,:d,:b,:spec)"""),
        dict(s=sid, d=dataset, b=target.branch_id, spec=command.model_dump_json()),
    )
    return Result(snapshot_id=sid, branch_id=target.branch_id, sample_count=len(members))


def _insert_action(
    c: Connection,
    dataset: str,
    snapshot: str,
    version: str,
    position: int,
    source: Source,
    action: Action,
) -> tuple[str, Sample]:
    # This key pins both the source revision and its exact presentation-frame map.
    binding: dict[str, JsonValue] = dict(
        dataset=dataset,
        snapshot=snapshot,
        item=source.item_id,
        scheme=source.set_id,
        revision=action.revision_id,
        start=action.start_us,
        end=action.end_us,
        first=action.first_frame,
        stop=action.stop_frame,
        pts=action.first_pts_us,
        auxiliary=source.auxiliary,
    )
    key = "action-" + content_digest(binding)
    c.execute(
        text("""INSERT INTO action_samples(id,dataset_id,parent_snapshot_id,parent_item_id,
        segment_set_id,revision_id,start_us,end_us,first_frame,stop_frame,first_pts_us,auxiliary_asset_id)
        VALUES(:key,:dataset,:snapshot,:item,:scheme,:revision,:start,:end,:first,:stop,:pts,:auxiliary)
        ON CONFLICT(id) DO NOTHING"""),
        dict(binding, key=key),
    )
    item = str(uuid4())
    name = f"{source.name} · {action.ordinal:04d}"
    c.execute(
        text("""INSERT INTO dataset_version_items
        (id,dataset_version_id,source_revision_id,recording_id,video_stream_id,sample_name,
         position,created_at,origin_item_id,action_id)
        SELECT :id,:v,source_revision_id,recording_id,video_stream_id,:name,:pos,:now,id,:key
        FROM dataset_version_items WHERE id=:parent"""),
        dict(
            id=item,
            v=version,
            name=name,
            pos=position,
            now=timestamp(),
            key=key,
            parent=source.item_id,
        ),
    )
    semantic = manifests.revision(
        c, dataset, source.stream, "semantic", description=action.description
    )
    return key, Sample(
        item, source.hand, semantic, source.calibration, name, source_stream=source.stream
    )


class SplitRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def sources(self, dataset: str, snapshot: str) -> list[Source]:
        with self.engine.connect() as c:
            history.snapshot(c, dataset, snapshot)
            members = rows(
                c,
                """SELECT x.*,i.sample_name,i.action_id,a.start_us,a.end_us,
               r.duration_us
               FROM dataset_snapshot_items x JOIN dataset_version_items i ON i.id=x.item_id
               JOIN recordings r ON r.id=i.recording_id
               LEFT JOIN segment_set_revisions z ON z.id=x.segment_set_id
               LEFT JOIN annotation_scopes a ON a.id=z.scope_id
               WHERE x.snapshot_id=:sid ORDER BY i.position""",
                sid=snapshot,
            )
            if any(m["action_id"] for m in members):
                raise ValueError("请从原始 Episode 快照拆分，不能再次拆分动作样本")
            layers = snapshot_layers(c, snapshot)
            return [
                Source(
                    item_id=m["item_id"],
                    name=m["sample_name"],
                    set_id=m["segment_set_id"],
                    offset=m["start_us"] or 0,
                    duration=(m["end_us"] - m["start_us"])
                    if m["end_us"]
                    else (m["duration_us"] or 0),
                    stream=m["video_stream_id"],
                    hand=m["hand_id"],
                    calibration=m["calibration_id"],
                    auxiliary=layers[m["item_id"]].sensors,
                    segments=selected(c, m["segment_set_id"]),
                )
                for m in members
            ]

    def video(self, stream: str) -> tuple[Asset, int | None, int]:
        with self.engine.connect() as c:
            row = history.one(
                c, "SELECT asset_id,sample_count,locator_json FROM streams WHERE id=:s", s=stream
            )
            return (
                get_asset(c, row["asset_id"]),
                row["sample_count"],
                json.loads(row["locator_json"]).get("track_index", 0),
            )

    def frame_source(self, dataset: str, snapshot: str, item: str) -> FrameSource:
        with self.engine.connect() as c:
            history.snapshot(c, dataset, snapshot)
            row = history.one(
                c,
                """SELECT a.*, k.parameters_json,s.asset_id,s.sample_count,s.locator_json
                FROM dataset_snapshot_items x JOIN dataset_version_items i ON i.id=x.item_id
                JOIN action_samples a ON a.id=i.action_id JOIN streams s ON s.id=x.video_stream_id
                LEFT JOIN camera_calibrations k ON k.id=x.calibration_id
                WHERE x.snapshot_id=:sid AND i.id=:item""",
                sid=snapshot,
                item=item,
            )
            return FrameSource(
                video=get_asset(c, row["asset_id"]),
                track=json.loads(row["locator_json"]).get("track_index", 0),
                count=row["sample_count"],
                first=row["first_frame"],
                stop=row["stop_frame"],
                origin=row["first_pts_us"],
                camera=CameraIntrinsics.model_validate_json(row["parameters_json"])
                if row["parameters_json"]
                else None,
                auxiliary=get_asset(c, row["auxiliary_asset_id"])
                if row["auxiliary_asset_id"]
                else None,
            )

    def replay(self, dataset: str, command: Split) -> Result | None:
        with self.engine.connect() as c:
            return _replay(c, dataset, command)

    def publish(
        self, dataset: str, command: Split, plan: Plan, sources: dict[str, Source]
    ) -> Result:
        with self.engine.begin() as c:
            acquire_writer(c)
            if result := _replay(c, dataset, command):
                return result
            dest = command.target
            snapshot = history.snapshot(c, dataset, dest.snapshot_id)
            if isinstance(dest, BranchCreate):
                branch = history.create_branch(c, dataset, dest)
                dest = Target(branch_id=branch["id"], revision=0, snapshot_id=dest.snapshot_id)
            history.branch(c, dataset, dest)
            version = str(uuid4())
            c.execute(
                text("""INSERT INTO dataset_versions
              (id,dataset_id,version_no,created_at,origin_kind,publication_state,source_version_id,stage)
              SELECT :v,:d,max(version_no)+1,:now,'split','building',:parent,'splitting'
              FROM dataset_versions WHERE dataset_id=:d"""),
                dict(v=version, d=dataset, now=timestamp(), parent=snapshot["version_id"]),
            )
            items = dict(
                _insert_action(c, dataset, dest.snapshot_id, version, pos, sources[a.item_id], a)
                for pos, a in enumerate(plan.actions)
            )
            c.execute(
                text("""UPDATE dataset_versions SET publication_state='published',
              published_at=:now,total_count=:count,completed_count=:count,stage='completed'
              WHERE id=:v"""),
                dict(v=version, now=timestamp(), count=len(items)),
            )
            return _finish(c, dataset, command, dest, version, items)


def remove_actions(c: Connection, dataset: str, command: RemoveActions) -> Result:
    if result := _replay(c, dataset, command):
        return result
    history.branch(c, dataset, command)
    version = history.snapshot(c, dataset, command.snapshot_id)["version_id"]
    items = manifests.load(c, command.snapshot_id)
    for key in command.action_ids:
        if key not in items or not items[key].source_stream:
            raise ValueError("只能移除当前快照中的独立动作样本")
        del items[key]
    new_version, members = history.materialize(c, dataset, version, items)
    return _finish(c, dataset, command, command, new_version, members)
