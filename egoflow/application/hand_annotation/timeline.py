"""Resolve and persist frame timing evidence for a version task input."""

import json
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from egoflow.connectors.reading import iter_batches
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.catalog import SourceCatalog
from egoflow.datasets.reading import DecodedVideoBatch, Selection
from egoflow.datasets.task_inputs import HandAnnotationInput
from egoflow.operators.hand_pose import HandPoseError
from egoflow.persistence.annotation_assets import publish_file
from egoflow.persistence.hand_annotation_tasks import HandAnnotationTaskRepository
from egoflow.persistence.quality import QualityRepository


def resolve_timeline(
    settings: LocalStorageConfig,
    repository: HandAnnotationTaskRepository,
    item: HandAnnotationInput,
) -> tuple[str, int]:
    if item["timeline_asset_id"] and item["duration_us"] is not None:
        return item["timeline_asset_id"], item["duration_us"]
    # Complete quality evidence can be reused even for an imported version.
    with closing(QualityRepository(settings)) as quality:
        metrics = quality.timeline_evidence(item["source_revision_id"], item["video_stream_id"])
    times: list[int] = []
    valid: list[bool] = []
    with closing(SourceCatalog(settings)) as catalog:
        manifest = catalog.get(item["source_revision_id"]).manifest
    record = next(r for r in manifest.recordings if str(r.id) == item["recording_id"])
    end = record.duration_us
    quality_checked = bool(metrics)
    if quality_checked:
        for i, metric in enumerate(metrics):
            if metric["frame_index"] != i or metric["time_us"] is None:
                raise HandPoseError("INVALID_TIMELINE", "清洗扫描没有完整逐帧时间证据")
            times.append(metric["time_us"])
            valid.append(not metric["corrupt"] and not metric["black"] and not metric["blurry"])
    else:
        selection = Selection(
            source_revision_id=UUID(item["source_revision_id"]),
            recording_id=UUID(item["recording_id"]),
            stream_id=UUID(item["video_stream_id"]),
            max_samples=1,
            max_bytes=64 * 1024 * 1024,
        )
        with closing(iter_batches(manifest, selection)) as batches:
            for batch in batches:
                if not isinstance(batch, DecodedVideoBatch):
                    raise HandPoseError("INVALID_TIMELINE", "输入不是 RGB 视频")
                for frame in batch.frames:
                    value = frame.reference.recording_time_us
                    if frame.reference.frame_index != len(times) or value is None:
                        raise HandPoseError("INVALID_TIMELINE", "视频缺少可靠的逐帧时间证据")
                    times.append(value)
                    valid.append(not frame.is_corrupt)
                    if len(times) > 100_000:
                        raise HandPoseError("INVALID_TIMELINE", "视频超出支持的帧数")
    if (
        not times
        or end is None
        or times[0] < 0
        or end <= times[-1]
        or any(a >= b for a, b in zip(times, times[1:], strict=False))
    ):
        raise HandPoseError("INVALID_TIMELINE", "视频时间轴或结束边界无效")
    with TemporaryDirectory(prefix="egoflow-hand-timeline-") as directory:
        path = Path(directory) / "timeline.json"
        path.write_text(
            json.dumps(
                dict(
                    timestamp_us=times,
                    source_frame_valid=valid,
                    source_quality_checked=quality_checked,
                )
            )
        )
        asset = publish_file(settings, path, "application/json")
    repository.register_timeline(asset)
    return str(asset.id), end
