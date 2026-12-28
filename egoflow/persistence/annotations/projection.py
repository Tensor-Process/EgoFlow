"""One read model for browsing and exporting immutable episode selections."""

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy import Connection

from egoflow.datasets.annotations.episodes import (
    action_label,
    episode_labels,
    on_episode,
    physical_label,
)
from egoflow.datasets.annotations.lineage import Lineage, PhysicalClip, SampleRef, trace
from egoflow.datasets.annotations.model import Segment
from egoflow.datasets.annotations.timeline import summarize
from egoflow.persistence.annotations.lineage import physical_clips
from egoflow.persistence.annotations.storage import resolve_scope
from egoflow.persistence.common import rows


@dataclass(frozen=True, kw_only=True)
class Entry:
    row: dict[str, Any]
    source: SampleRef
    lineage: Lineage
    clip: PhysicalClip | None
    projected: tuple[Segment, ...] | None = None

    @property
    def segment_count(self) -> int:
        return len(self.projected) if self.projected is not None else self.row["segment_count"] or 0

    @property
    def gap_count(self) -> int:
        return self.row["gap_count"] if self.row["gap_count"] is not None else 1

    @property
    def changed(self) -> bool:
        original = self.clip.description if self.clip else self.row["original"]
        return bool(self.row["description"] != original)


def entries(
    c: Connection, dataset: str, sid: str, wanted: tuple[str, ...] | None = None
) -> list[Entry]:
    records = rows(
        c,
        """SELECT x.*,i.sample_name,i.action_id,s.asset_id,s.sample_count,s.locator_json,
        z.segment_count,z.gap_count,z.covered_us,
        ed.hdf5_asset_id AS original_hdf5,k.parameters_json,an.description,
        hn.artifact_id AS normalized_asset,hn.parser_version,
        ha.raw_zip_asset_id,ha.inference_request_id,ha.intrinsics_sha256,
        ha.video_stream_id AS prediction_stream,
        a.first_frame,a.stop_frame,a.first_pts_us,
        a.revision_id,a.segment_set_id AS parent_set,a.parent_snapshot_id,a.parent_item_id,
        seg.description AS original,seg.start_us,seg.end_us,seg.track,seg.segment_id,
        seg.review_state,seg.origin,px.semantic_id AS parent_semantic,par.description AS instruction
        FROM dataset_snapshot_items x JOIN dataset_version_items i ON i.id=x.item_id
        JOIN streams s ON s.id=x.video_stream_id
        LEFT JOIN segment_set_revisions z ON z.id=x.segment_set_id
        LEFT JOIN camera_calibrations k ON k.id=x.calibration_id
        LEFT JOIN annotation_revisions an ON an.id=x.semantic_id
        LEFT JOIN annotation_revisions hand ON hand.id=x.hand_id
        LEFT JOIN hand_pose_normalizations hn ON hn.id=hand.normalization_id
        LEFT JOIN hand_pose_annotations ha ON ha.id=hn.annotation_id
            AND ha.calibration_id=x.calibration_id AND ha.calibration_id=hand.calibration_id
            AND EXISTS (SELECT 1 FROM streams ps JOIN assets v ON v.id=ps.asset_id
                        WHERE ps.id=ha.video_stream_id AND v.sha256=ha.video_sha256)
        LEFT JOIN egodex_annotations ed ON ed.id=hand.native_id
            AND ed.video_stream_id=x.video_stream_id
        LEFT JOIN action_samples a ON a.id=i.action_id
        LEFT JOIN segment_revisions seg ON seg.id=a.revision_id
        LEFT JOIN dataset_snapshot_items px ON px.item_id=a.parent_item_id
            AND px.snapshot_id=a.parent_snapshot_id
        LEFT JOIN annotation_revisions par ON par.id=px.semantic_id
        WHERE x.dataset_id=:dataset AND x.snapshot_id=:sid ORDER BY i.position""",
        dataset=dataset,
        sid=sid,
    )
    if wanted is not None:
        keys = set(wanted)
        records = [r for r in records if r["item_id"] in keys]
        if len(records) != len(wanted):
            raise ValueError("请选择该发布版本中的有效样本，不能重复选择")
    clips = physical_clips(c, sid)
    items = []
    for row in records:
        logical = row["action_id"] is not None
        source = SampleRef(
            snapshot=row["parent_snapshot_id"] if logical else sid,
            item=row["parent_item_id"] if logical else row["item_id"],
            stream=row["video_stream_id"],
            segment_set=row["parent_set"] if logical else row["segment_set_id"],
            instruction_id=row["parent_semantic"] if logical else row["semantic_id"],
            instruction=row["instruction"] if logical else row["description"],
        )
        items.append(
            Entry(
                row=row,
                source=source,
                lineage=trace(source, logical=logical, clips=clips),
                clip=None if logical else clips.get(source.stream),
            )
        )
    return items


def project(c: Connection, dataset: str, items: list[Entry]) -> list[Entry]:
    """Group only selected children. Never follow a mutable head or group by file name."""
    groups: dict[str, dict[str, list[Entry]]] = defaultdict(lambda: defaultdict(list))
    for child in items:
        root = child.lineage.root
        groups[root.snapshot][root.item].append(child)

    occurrences = Counter(i.row["segment_id"] for i in items if i.row["action_id"])

    def label(child: Entry, offset: int) -> Segment:
        row = child.row
        interval = child.lineage.clip_range
        if child.clip and interval:
            segment = physical_label(
                child.clip, interval.end_us - interval.start_us, row["description"]
            )
        else:
            original = Segment(
                segment_id=row["segment_id"],
                revision_id=row["revision_id"],
                track=row["track"],
                start_us=row["start_us"],
                end_us=row["end_us"],
                description=row["original"],
                review_state=row["review_state"],
                origin=row["origin"],
            )
            segment = action_label(original, row["description"])
            # Keep original identifiers for ordinary split/round trips. A union may
            # contain independent children of the same parent label.
            if occurrences[original.segment_id] > 1:
                segment = segment.model_copy(update={"segment_id": row["action_id"]})
            if child.changed:
                segment = segment.model_copy(
                    update={"revision_id": row["semantic_id"] or row["action_id"]}
                )
        return on_episode(segment, interval, offset, logical=bool(row["action_id"]))

    result = []
    for sid, children in groups.items():
        for parent in entries(c, dataset, sid, tuple(children)):
            ref = parent.source
            group = children[ref.item]
            if len(group) == 1 and group[0].lineage.unit == "episode":
                result.append(parent)
                continue
            if parent.lineage.unit != "episode" or any(i.lineage.unit == "episode" for i in group):
                raise ValueError("无法唯一确定长程任务和动作区间的来源")
            scope = resolve_scope(c, ref.item, ref.segment_set)
            segments = episode_labels((label(i, scope.start_us) for i in group), scope.duration_us)
            summary = summarize(segments, scope.duration_us)
            row = dict(parent.row, gap_count=len(summary.gaps), covered_us=summary.covered_us)
            result.append(replace(parent, row=row, projected=segments))
    return result
