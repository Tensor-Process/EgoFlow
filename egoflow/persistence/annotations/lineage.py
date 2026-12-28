"""Read the original task inputs for physical clips even after a merge or reannotation."""

from sqlalchemy import Connection

from egoflow.datasets.annotations.lineage import PhysicalClip, SampleRef, TimeRange
from egoflow.persistence.common import rows


def physical_clips(c: Connection, sid: str) -> dict[str, PhysicalClip]:
    # UNION terminates on corrupt cycles. The domain walk then reports the offending chain.
    links = rows(
        c,
        """WITH RECURSIVE sources(stream, dataset) AS (
            SELECT video_stream_id,dataset_id FROM dataset_snapshot_items WHERE snapshot_id=:sid
            UNION
            SELECT i.video_stream_id,s.dataset FROM sources s
            JOIN semantic_caption_clips clip ON clip.video_stream_id=s.stream
            JOIN dataset_version_items i ON i.id=clip.input_item_id
        )
        SELECT clip.id,clip.video_stream_id,clip.start_us,clip.end_us,clip.needs_review,
            clip.description,x.snapshot_id,x.item_id,x.video_stream_id AS input_stream,
            x.segment_set_id,x.semantic_id,an.description AS instruction
        FROM sources s JOIN semantic_caption_clips clip ON clip.video_stream_id=s.stream
        LEFT JOIN dataset_task_outputs o ON o.task_id=clip.task_id AND o.dataset_id=s.dataset
        -- Pre-0021 jobs have no task receipt. Bootstrap sealed the original output
        -- with exactly one parent. Never guess from the current branch or latest label.
        LEFT JOIN dataset_version_items created ON o.task_id IS NULL
            AND created.id=clip.output_item_id
        LEFT JOIN dataset_snapshot_parents p ON p.snapshot_id=(
            SELECT boot.id FROM dataset_snapshots boot
            WHERE boot.version_id=created.dataset_version_id AND boot.dataset_id=s.dataset
              AND boot.operation='semantic' ORDER BY boot.snapshot_no LIMIT 1
        )
        LEFT JOIN dataset_snapshot_items x ON x.snapshot_id=coalesce(o.input_id,p.parent_id)
            AND x.item_id=clip.input_item_id AND x.dataset_id=s.dataset
        LEFT JOIN annotation_revisions an ON an.id=x.semantic_id""",
        sid=sid,
    )
    result = {}
    for r in links:
        stream = r["video_stream_id"]
        if not r["item_id"] or stream in result:
            raise ValueError("无法确认历史切片的父任务，不能安全划分训练集和评估集")
        result[stream] = PhysicalClip(
            id=r["id"],
            parent=SampleRef(
                snapshot=r["snapshot_id"],
                item=r["item_id"],
                stream=r["input_stream"],
                segment_set=r["segment_set_id"],
                instruction_id=r["semantic_id"],
                instruction=r["instruction"],
            ),
            interval=TimeRange(start_us=r["start_us"], end_us=r["end_us"]),
            description=r["description"],
            needs_review=bool(r["needs_review"]),
        )
    return result
