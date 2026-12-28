"""Native EgoDex annotation artifacts are independent of inference tasks."""

from alembic import op

revision = "0018_egodex_native"
down_revision = "0017_raw_video_datasets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE egodex_annotations (
        id TEXT PRIMARY KEY NOT NULL,
        video_stream_id TEXT NOT NULL UNIQUE REFERENCES streams(id),
        hdf5_asset_id TEXT NOT NULL REFERENCES assets(id),
        artifact_id TEXT NOT NULL REFERENCES assets(id),
        calibration_id TEXT NOT NULL REFERENCES camera_calibrations(id),
        thumbnail_asset_id TEXT REFERENCES assets(id),
        has_hand INTEGER NOT NULL CHECK(has_hand IN (0,1)),
        draw_state TEXT NOT NULL CHECK(draw_state IN ('drawn','no_drawable_hand')),
        summary_json TEXT NOT NULL CHECK(json_valid(summary_json)),
        created_at TEXT NOT NULL,
        CHECK((thumbnail_asset_id IS NOT NULL)=(draw_state='drawn')),
        CHECK(has_hand=1 OR draw_state='no_drawable_hand'))""")
    op.execute("""CREATE TRIGGER egodex_annotation_scope BEFORE INSERT ON egodex_annotations
        WHEN NOT EXISTS (
          SELECT 1 FROM streams rgb JOIN streams camera ON camera.recording_id=rgb.recording_id
          JOIN source_revisions v ON v.id=rgb.source_revision_id
          JOIN sources s ON s.id=v.source_id
          WHERE rgb.id=NEW.video_stream_id AND rgb.modality='rgb'
          AND camera.modality='camera_pose' AND camera.asset_id=NEW.hdf5_asset_id
          AND s.adapter_name='egodex')
        BEGIN SELECT RAISE(ABORT,'invalid EgoDex recording'); END""")
    for action in ("UPDATE", "DELETE"):
        op.execute(f"""CREATE TRIGGER egodex_annotation_no_{action.lower()}
        BEFORE {action} ON egodex_annotations
        BEGIN SELECT RAISE(ABORT,'immutable EgoDex annotation'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve native annotations")
