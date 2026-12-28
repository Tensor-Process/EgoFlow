"""Repair an existing semantic result without modifying any sealed snapshot."""

from contextlib import closing
from itertools import groupby
from typing import Any

from egoflow.application.semantic_caption.clip_layers import inherit, prepare
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.versioning.contracts import Target
from egoflow.persistence.common import acquire_writer, rows
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository
from egoflow.persistence.semantic_caption_tasks.inheritance import attach, parent_for, select_layers
from egoflow.persistence.sqlite import require_current_schema
from egoflow.persistence.versioning import history
from egoflow.persistence.versioning.manifests import load, seal


def repair(settings: LocalStorageConfig, dataset: str, target: Target) -> str:
    with closing(SemanticCaptionTaskRepository(settings)) as repo:
        with repo.engine.connect() as c:
            require_current_schema(c)
            history.branch(c, dataset, target)
            base = history.snapshot(c, dataset, target.snapshot_id)
            task = history.one(
                c,
                """SELECT task_id FROM dataset_task_outputs
                WHERE dataset_id=:d AND result_id=:sid AND kind='semantic'""",
                d=dataset,
                sid=target.snapshot_id,
            )["task_id"]
            clips = rows(
                c,
                """SELECT clip.*,x.hand_id,x.calibration_id FROM semantic_caption_clips clip
                JOIN dataset_snapshot_items x ON x.item_id=clip.output_item_id
                    AND x.snapshot_id=:sid AND x.video_stream_id=clip.video_stream_id
                WHERE clip.task_id=:task ORDER BY clip.input_item_id,clip.start_us""",
                sid=target.snapshot_id,
                task=task,
            )
        # Do the expensive media work without holding the SQLite writer.
        prepared: list[dict[str, Any]] = []
        for item, group in groupby(clips, key=lambda clip: clip["input_item_id"]):
            parent = parent_for(repo.engine, task, item)
            if not parent:
                continue
            source = prepare(parent)
            for clip in group:
                if clip["calibration_id"] not in (None, parent.calibration_id):
                    raise ValueError("切片已有不同的标定，已停止补全")
                if clip["hand_id"] or (clip["calibration_id"] and not parent.hand_id):
                    continue
                # Older exports used time-based seeking. A cut between source frames
                # can round to a different frame despite having the same frame count.
                block = source.interval(clip["start_us"], clip["end_us"])
                if parent.hands and abs(source.times[block.start] - clip["start_us"]) > 1:
                    raise ValueError("旧切片起点不在源帧边界上，无法确认逐帧映射")
                clip["layers"] = inherit(repo, source, clip)
                prepared.append(clip)
        if not prepared:
            return target.snapshot_id
        with repo.engine.begin() as c:
            acquire_writer(c)
            history.branch(c, dataset, target)
            items = load(c, target.snapshot_id)
            if len(items) != len(clips):
                raise ValueError("切片与快照成员不匹配")
            for part in prepared:
                attach(c, part["id"], part["video_stream_id"], part["layers"])
            select_layers(c, task, items)
            for part in prepared:
                sample = items[part["video_stream_id"]]
                layers = part["layers"]
                if sample.calibration != layers.calibration_id or (
                    layers.parent_hand_id and not sample.hand
                ):
                    raise ValueError("切片继承结果不完整")
            sid = seal(
                c,
                dataset,
                base["version_id"],
                items,
                [target.snapshot_id],
                "inherit",
                "补全切片标注与相机标定",
            )
            history.advance(c, dataset, target, sid)
            return sid
