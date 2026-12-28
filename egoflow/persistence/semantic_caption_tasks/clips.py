"""Caption sample queries and atomic, fenced clip publication."""

import json
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from egoflow.core.errors import JobError
from egoflow.persistence.common import rows, timestamp
from egoflow.persistence.semantic_caption_tasks.inheritance import attach


def ready_samples(engine: Engine, task: str) -> Iterator[list[dict[str, Any]]]:
    with engine.connect() as c:
        pending = rows(
            c,
            "SELECT input_item_id FROM semantic_caption_samples WHERE task_id=:task AND "
            "status='pending'",
            task=task,
        )
    for sample in pending:
        with engine.connect() as c:
            windows = rows(
                c,
                """SELECT w.*,n.result_json FROM semantic_caption_windows w
              LEFT JOIN caption_normalizations n ON n.id=w.normalization_id
              WHERE w.task_id=:task AND json_extract(w.source_json,'$.input_item_id')=:item
              ORDER BY w.position""",
                task=task,
                item=sample["input_item_id"],
            )
        if not windows or any(window["status"] != "succeeded" for window in windows):
            continue
        for window in windows:
            for key in ("input", "source", "result"):
                window[key] = json.loads(window[key + "_json"])
        yield windows


def commit_clips(
    engine: Engine, task: str, run: str, item: str, parts: list[dict[str, Any]]
) -> None:
    with engine.begin() as c:
        owner = rows(
            c,
            """SELECT dt.output_version_id FROM semantic_caption_dataset_tasks dt
          JOIN semantic_caption_tasks t ON t.id=dt.task_id
          JOIN semantic_caption_runs r ON r.id=t.active_run_id
          WHERE t.id=:task AND t.active_run_id=:run AND t.status='running' AND
          r.status='running'""",
            task=task,
            run=run,
        )
        if not owner:
            raise JobError("STALE_TASK_OWNER", "caption owner changed during clip export")
        if rows(
            c,
            "SELECT input_item_id FROM semantic_caption_samples WHERE task_id=:task AND "
            "input_item_id=:item AND status='completed'",
            task=task,
            item=item,
        ):
            return
        output = owner[0]["output_version_id"]
        position: int = c.execute(
            text("SELECT count(*) FROM dataset_version_items WHERE dataset_version_id=:id"),
            {"id": output},
        ).scalar_one()
        for offset, part in enumerate(parts):
            output_item = str(uuid4())
            clip = str(uuid4())
            layers = part.get("layers")
            c.execute(
                text("""INSERT INTO semantic_caption_clips(id,task_id,input_item_id,output_item_id,
              source_revision_id,recording_id,video_stream_id,video_asset_id,sample_name,
              start_us,end_us,description,needs_review,provenance_json)
              VALUES(:id,:task,:item,:output_item,:source_revision_id,:recording_id,:video_stream_id,
              :video_asset_id,:sample_name,:start_us,:end_us,:description,:needs_review,:provenance)"""),
                dict(
                    part,
                    id=clip,
                    task=task,
                    item=item,
                    output_item=output_item,
                    provenance=json.dumps(
                        {
                            "normalization_id": part["normalization_id"],
                            "partition": "overlap-midpoint/1",
                            "hand_annotations": "inherited"
                            if layers and layers.artifact
                            else "not_inherited",
                        }
                    ),
                ),
            )
            c.execute(
                text("""INSERT INTO dataset_version_items(id,dataset_version_id,source_revision_id,
              recording_id,video_stream_id,sample_name,position,created_at,origin_item_id)
              VALUES(:id,:version,:source_revision_id,:recording_id,:video_stream_id,:sample_name,
              :position,:now,:origin)"""),
                dict(
                    part,
                    id=output_item,
                    version=output,
                    position=position + offset,
                    now=timestamp(),
                    origin=item,
                ),
            )
            if layers:
                attach(c, clip, part["video_stream_id"], layers)
        c.execute(
            text(
                "UPDATE semantic_caption_samples SET status='completed' WHERE "
                "task_id=:task AND input_item_id=:item"
            ),
            dict(task=task, item=item),
        )
