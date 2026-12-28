"""Read the selected parent layers and attach derived artifacts to a clip atomically."""

from dataclasses import dataclass, replace
from uuid import uuid4

from sqlalchemy import Connection, Engine, text

from egoflow.datasets.calibration_contracts import CameraIntrinsics
from egoflow.datasets.contracts import Asset
from egoflow.datasets.versioning.merge import Manifest
from egoflow.persistence.annotation_assets import get_asset, register_asset
from egoflow.persistence.annotations.layers import snapshot_layers
from egoflow.persistence.common import rows, timestamp


@dataclass(frozen=True)
class Parent:
    calibration_id: str
    camera: CameraIntrinsics
    hand_id: str | None
    video: Asset
    frames: int
    hands: Asset | None
    auxiliary: Asset | None


@dataclass(frozen=True)
class Inherited:
    calibration_id: str
    parent_hand_id: str | None
    artifact: Asset | None
    thumbnail: Asset | None


def parent_for(engine: Engine, task: str, item: str) -> Parent | None:
    with engine.connect() as c:
        parents = rows(
            c,
            """SELECT x.calibration_id,k.parameters_json,x.hand_id,s.asset_id,s.sample_count,
                t.input_id
            FROM dataset_task_outputs t
            JOIN dataset_snapshot_items x ON x.snapshot_id=t.input_id AND x.item_id=:item
            JOIN streams s ON s.id=x.video_stream_id
            JOIN camera_calibrations k ON k.id=x.calibration_id
            WHERE t.task_id=:task AND t.kind='semantic'""",
            task=task,
            item=item,
        )
        if not parents:
            return None
        p = parents[0]
        layers = snapshot_layers(c, p["input_id"], item)[item]
        return Parent(
            calibration_id=p["calibration_id"],
            camera=CameraIntrinsics.model_validate_json(p["parameters_json"]),
            hand_id=p["hand_id"],
            video=get_asset(c, p["asset_id"]),
            frames=p["sample_count"],
            hands=get_asset(c, layers.hands) if layers.hands else None,
            auxiliary=get_asset(c, layers.sensors)
            if layers.sensors and layers.sensors != layers.hands
            else None,
        )


def clip_video(engine: Engine, stream: str) -> tuple[Asset, int, int]:
    with engine.connect() as c:
        r = c.execute(
            text("""SELECT s.asset_id,s.sample_count,r.duration_us
            FROM streams s JOIN recordings r ON r.id=s.recording_id
            WHERE s.id=:stream AND s.modality='rgb'"""),
            {"stream": stream},
        ).one()
        return get_asset(c, r.asset_id), r.sample_count, r.duration_us


def attach(c: Connection, clip: str, stream: str, layers: Inherited) -> None:
    params = dict(
        id=str(uuid4()),
        stream=stream,
        camera=layers.calibration_id,
        evidence=f"Temporal clip {clip}, unchanged pixel coordinates",
        now=timestamp(),
        clip=clip,
        parent=layers.parent_hand_id,
    )
    c.execute(
        text("""INSERT INTO video_calibration_bindings
        (id,video_stream_id,calibration_id,evidence,created_at)
        SELECT :id,:stream,:camera,:evidence,:now WHERE NOT EXISTS
        (SELECT 1 FROM video_calibration_bindings WHERE video_stream_id=:stream)"""),
        params,
    )
    if not c.scalar(
        text("""SELECT 1 FROM video_calibration_bindings
        WHERE video_stream_id=:stream AND calibration_id=:camera"""),
        params,
    ):
        raise ValueError("切片已有不同的标定，无法继承")
    if not layers.artifact:
        return
    # Multiple branches may independently repair the same historical result.
    if c.scalar(
        text("""SELECT 1 FROM annotation_revisions
        WHERE source_clip_id=:clip AND parent_id=:parent AND calibration_id=:camera"""),
        params,
    ):
        return
    register_asset(c, layers.artifact)
    if layers.thumbnail:
        register_asset(c, layers.thumbnail)
    c.execute(
        text("""INSERT INTO annotation_revisions
        (id,dataset_id,video_stream_id,kind,native_id,normalization_id,calibration_id,
         parent_id,source_clip_id,clip_artifact_id,clip_thumbnail_id,created_at)
        SELECT :id,p.dataset_id,:stream,'hand',p.native_id,p.normalization_id,:camera,
            p.id,:clip,:artifact,:thumbnail,:now FROM annotation_revisions p WHERE p.id=:parent
        RETURNING id"""),
        dict(
            params,
            id=str(uuid4()),
            artifact=str(layers.artifact.id),
            thumbnail=str(layers.thumbnail.id) if layers.thumbnail else None,
        ),
    ).scalar_one()


def select_layers(c: Connection, task: str, items: Manifest) -> None:
    """Always take the calibration pinned at admission, even if a binding later changes."""
    for r in c.execute(
        text("""SELECT clip.video_stream_id,x.calibration_id,h.id AS hand
        FROM semantic_caption_clips clip
        JOIN dataset_task_outputs t ON t.task_id=clip.task_id
        JOIN dataset_snapshot_items x ON x.snapshot_id=t.input_id AND x.item_id=clip.input_item_id
        LEFT JOIN annotation_revisions h ON h.source_clip_id=clip.id
        WHERE t.task_id=:task AND x.calibration_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM video_calibration_bindings b WHERE b.video_stream_id=clip.video_stream_id
                AND b.calibration_id=x.calibration_id)"""),
        dict(task=task),
    ):
        key = r.video_stream_id
        items[key] = replace(items[key], hand=r.hand, calibration=r.calibration_id)
