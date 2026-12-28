"""Resolve immutable release selections. Only recording a finished delivery needs a writer."""

import json
from collections import defaultdict
from functools import cache

from sqlalchemy import Connection, Engine, text

from egoflow.core.contracts import content_digest
from egoflow.datasets.annotations.episodes import action_label, physical_label
from egoflow.datasets.annotations.exporting import (
    Basis,
    Delivery,
    ExportInfo,
    ExportSpec,
    Media,
    Member,
    ParentChoice,
    Prediction,
    Unit,
)
from egoflow.datasets.annotations.lineage import FrameRange, SampleRef
from egoflow.datasets.annotations.model import AnnotationScope, Segment
from egoflow.datasets.annotations.splitting import Source
from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.exports.contracts import Command, Descriptor, InfoV2, Result, decode_receipt
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.persistence.annotation_assets import get_asset
from egoflow.persistence.annotations.layers import snapshot_layers
from egoflow.persistence.annotations.projection import Entry, entries, project
from egoflow.persistence.annotations.statistics import (
    action_stats,
    projected_stats,
    snapshot_counts,
)
from egoflow.persistence.annotations.storage import resolve_scope, selected
from egoflow.persistence.common import acquire_writer, rows
from egoflow.persistence.versioning.history import Record, one


def _release(c: Connection, dataset: str, rid: str) -> Record:
    return one(
        c,
        """SELECT r.snapshot_id,s.manifest_sha256 FROM dataset_releases r
        JOIN dataset_snapshots s ON s.id=r.snapshot_id AND s.dataset_id=r.dataset_id
        WHERE r.dataset_id=:d AND r.id=:r""",
        d=dataset,
        r=rid,
    )


def _unit(items: list[Entry]) -> Unit:
    kinds = {i.lineage.unit for i in items}
    if len(kinds) > 1:
        raise ValueError("混合粒度的历史清单请先按来源分别发布")
    return next(iter(kinds), "episode")


def _parents(c: Connection, dataset: str, items: list[Entry]) -> list[ParentChoice]:
    groups: dict[str, list[Entry]] = defaultdict(list)
    for i in items:
        if i.lineage.unit == "segment":
            groups[i.lineage.root.snapshot].append(i)
    result = []
    for sid, group in groups.items():
        for row in rows(
            c,
            """SELECT s.snapshot_no,r.id AS release_id,r.name FROM dataset_snapshots s
            LEFT JOIN dataset_releases r ON r.snapshot_id=s.id AND r.dataset_id=s.dataset_id
            WHERE s.id=:s AND s.dataset_id=:d ORDER BY r.created_at""",
            s=sid,
            d=dataset,
        ):
            result.append(
                ParentChoice(
                    **row,
                    snapshot_id=sid,
                    members=len(group),
                    episodes=len({i.lineage.root.item for i in group}),
                    changed=sum(i.changed for i in group),
                )
            )
    return result


def _members(c: Connection, items: list[Entry]) -> tuple[Member, ...]:
    @cache
    def asset(key: str) -> Asset:
        return get_asset(c, key)

    @cache
    def revisions(key: str | None) -> dict[str, Segment]:
        return {s.revision_id: s for s in selected(c, key)}

    @cache
    def scope_for(ref: SampleRef) -> AnnotationScope:
        return resolve_scope(c, ref.item, ref.segment_set)

    layers = {sid: snapshot_layers(c, sid) for sid in {e.row["snapshot_id"] for e in items}}
    result = []
    for entry in items:
        i, ref = entry.row, entry.source
        root = entry.lineage.root
        scope, episode = scope_for(ref), scope_for(root)
        layer = layers[i["snapshot_id"]][i["item_id"]]
        binding = None
        segments: tuple[Segment, ...]
        action_id = i["action_id"]
        if entry.projected is not None:
            segments = entry.projected
        elif action_id:
            seg = revisions(ref.segment_set)[i["revision_id"]]
            segments = (action_label(seg, i["description"]),)
            binding = FrameRange(
                first=i["first_frame"], stop=i["stop_frame"], origin_us=i["first_pts_us"]
            )
        elif entry.clip:
            action_id = entry.clip.id
            segments = (physical_label(entry.clip, scope.duration_us, i["description"]),)
        else:
            segments = tuple(revisions(ref.segment_set).values())
        source = Source(
            item_id=i["item_id"],
            name=i["sample_name"],
            set_id=ref.segment_set if entry.projected is None else None,
            offset=scope.start_us,
            duration=scope.duration_us,
            stream=ref.stream,
            hand=i["hand_id"],
            calibration=i["calibration_id"],
            auxiliary=layer.sensors,
            segments=segments,
        )
        media = Media(
            video=asset(i["asset_id"]),
            prediction=Prediction(
                normalized=asset(i["normalized_asset"]),
                raw=asset(i["raw_zip_asset_id"]) if i["raw_zip_asset_id"] else None,
                parser=i["parser_version"],
                job_id=i["inference_request_id"],
                intrinsics_sha256=i["intrinsics_sha256"],
            )
            if i["prediction_stream"] in (ref.stream, root.stream)
            else None,
            original_hdf5=asset(i["original_hdf5"]) if i["original_hdf5"] else None,
            track=json.loads(i["locator_json"]).get("track_index", 0),
            count=i["sample_count"],
            hands=asset(layer.hands) if layer.hands else None,
            auxiliary=asset(layer.sensors) if layer.sensors else None,
            camera=CameraIntrinsics.model_validate_json(i["parameters_json"])
            if i["parameters_json"]
            else None,
        )
        result.append(
            Member(
                source=source,
                media=media,
                episode_id=episode.episode_id or episode.recording_id,
                lineage=entry.lineage,
                action_id=action_id,
                action_label_id=i["semantic_id"] if action_id else None,
                binding=binding,
            )
        )
    return tuple(result)


def _prior(c: Connection, dataset: str, rid: str, cmd: Command) -> Result | None:
    prior = rows(
        c,
        """SELECT * FROM training_exports
        WHERE dataset_id=:d AND request_id=:k""",
        d=dataset,
        k=cmd.request_id,
    )
    if not prior:
        return None
    r = prior[0]
    if r["release_id"] != rid or r["request_digest"] != content_digest(cmd.model_dump(mode="json")):
        raise GalleryError("REQUEST_CONFLICT", "导出编号已用于其他请求")
    return decode_receipt(r["receipt"])


class ExportRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def info(
        self, dataset: str, rid: str, targets: list[Descriptor] | None = None
    ) -> ExportInfo | InfoV2:
        with self.engine.connect() as c:
            items = entries(c, dataset, _release(c, dataset, rid)["snapshot_id"])
            prior = rows(
                c,
                """SELECT receipt FROM training_exports
                WHERE release_id=:r AND dataset_id=:d ORDER BY created_at DESC""",
                r=rid,
                d=dataset,
            )
            unit = _unit(items)
            history = [decode_receipt(r["receipt"]) for r in prior]
            if targets is not None:
                return InfoV2(
                    unit=unit,
                    episode_projection=unit == "segment",
                    members=len(items),
                    parents=_parents(c, dataset, items),
                    history=history,
                    targets=targets,
                )
            return ExportInfo(
                unit=unit,
                episode_projection=unit == "segment",
                members=len(items),
                parents=_parents(c, dataset, items),
                history=[h for h in history if isinstance(h, Delivery)],
            )

    def basis(self, dataset: str, rid: str, spec: ExportSpec) -> Basis:
        with self.engine.connect() as c:
            release = _release(c, dataset, rid)
            sid = release["snapshot_id"]
            # item_ids always address the requested release, before lifting to parents.
            items = entries(c, dataset, sid, spec.item_ids)
            total = len(items)
            source_items = tuple((i.lineage.root.item, i.row["item_id"]) for i in items)
            parent = None
            retained: frozenset[str] = frozenset()
            unit = _unit(items)
            lift = unit == "segment" and spec.unit == "episode"
            if lift and not spec.parent_release_id:
                # Keep the release selection and its labels, even after child edits/removals.
                items = project(c, dataset, items)
            elif lift:
                parent = next(
                    (
                        p
                        for p in _parents(c, dataset, items)
                        if p.release_id and p.release_id == spec.parent_release_id
                    ),
                    None,
                )
                if not parent:
                    raise ValueError("请先选择已发布且可追溯的父任务版本")
                release = _release(c, dataset, spec.parent_release_id or "")
                group = [i for i in items if i.lineage.root.snapshot == parent.snapshot_id]
                retained = frozenset(i.row["revision_id"] for i in group if i.row["revision_id"])
                if spec.item_ids is not None and len(group) != total:
                    raise ValueError("所选动作包含不属于该父任务版本的样本")
                ids = {i.lineage.root.item for i in group}
                items = entries(c, dataset, parent.snapshot_id, tuple(ids))
                if len(items) != len(ids) or _unit(items) != "episode":
                    raise ValueError("父任务缺失或仍为动作清单，无法恢复完整任务")
            elif spec.parent_release_id:
                raise ValueError("该导出无需另选父任务版本")
            source_sid = release["snapshot_id"]
            if spec.item_ids or parent:
                stats = snapshot_counts(c, [source_sid])[source_sid].episode_stats
            elif unit == "segment" and not lift:
                stats = action_stats(c, dataset, sid, items)
            else:
                stats = projected_stats(items)
            return Basis(
                episode_stats=stats,
                release_id=rid,
                release_snapshot=sid,
                source_release_id=spec.parent_release_id or rid,
                snapshot_id=release["snapshot_id"],
                manifest_sha256=release["manifest_sha256"],
                members=total,
                selected=_members(c, items),
                parent=parent,
                retained=retained,
                source_items=source_items,
            )

    def prior(self, dataset: str, rid: str, cmd: Command) -> Result | None:
        with self.engine.connect() as c:
            return _prior(c, dataset, rid, cmd)

    def save(self, dataset: str, cmd: Command, result: Result) -> Result:
        with self.engine.begin() as c:
            acquire_writer(c)
            if prior := _prior(c, dataset, result.release_id, cmd):
                return prior
            _release(c, dataset, result.release_id)
            c.execute(
                text("""INSERT INTO training_exports(id,dataset_id,release_id,source_release_id,
                request_id,request_digest,receipt,created_at)
                VALUES(:id,:d,:r,:s,:key,:digest,:receipt,:now)"""),
                dict(
                    id=result.id,
                    d=dataset,
                    r=result.release_id,
                    s=result.source_release_id,
                    key=cmd.request_id,
                    digest=content_digest(cmd.model_dump(mode="json")),
                    receipt=result.model_dump_json(),
                    now=result.created_at,
                ),
            )
            return result

    def delivery(self, dataset: str, rid: str, identifier: str) -> Result:
        with self.engine.connect() as c:
            row = one(
                c,
                """SELECT receipt FROM training_exports
                WHERE dataset_id=:d AND release_id=:r AND id=:id""",
                d=dataset,
                r=rid,
                id=identifier,
            )
            return decode_receipt(row["receipt"])
