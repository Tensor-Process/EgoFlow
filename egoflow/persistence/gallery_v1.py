"""Frozen 0009 schema. Later changes require another migration."""

import sqlite3
from collections.abc import Iterator

SQL = r"""
-- 2026-11-18 REVIEW DRAFT ONLY. Not an installed Alembic migration.
-- Application must enable SQLite foreign_keys and apply the cross-table guards
-- documented in dataset-details-proposal.md for INSERT and UPDATE paths.
-- Existing catalog and hand-pose tables retain their original definitions.

CREATE TABLE datasets (
    id TEXT NOT NULL PRIMARY KEY,
    deleted_at TEXT,
    name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 50),
    format_type TEXT NOT NULL CHECK(format_type = 'egodex'),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE dataset_versions (
    id TEXT NOT NULL PRIMARY KEY,
    dataset_id TEXT NOT NULL REFERENCES datasets(id) ON DELETE RESTRICT,
    version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no>=1),
    import_status TEXT NOT NULL
      CHECK(import_status IN ('created','importing','succeeded','failed')),
    created_at TEXT NOT NULL,
    imported_at TEXT,
    directory_uri TEXT,
    stage TEXT NOT NULL DEFAULT 'created',
    total_count INTEGER NOT NULL DEFAULT 0 CHECK(total_count>=0),
    completed_count INTEGER NOT NULL DEFAULT 0
      CHECK(completed_count>=0 AND completed_count<=total_count),
    error_code TEXT,
    error_detail TEXT,
    UNIQUE(dataset_id, version_no),
    CHECK((import_status='succeeded') = (imported_at IS NOT NULL))
);

CREATE TABLE dataset_version_items (
    id TEXT NOT NULL PRIMARY KEY,
    dataset_version_id TEXT NOT NULL REFERENCES dataset_versions(id) ON DELETE RESTRICT,
    source_revision_id TEXT NOT NULL REFERENCES source_revisions(id) ON DELETE RESTRICT,
    recording_id TEXT NOT NULL REFERENCES recordings(id) ON DELETE RESTRICT,
    video_stream_id TEXT NOT NULL REFERENCES streams(id) ON DELETE RESTRICT,
    sample_name TEXT NOT NULL CHECK(length(sample_name)>0),
    position INTEGER NOT NULL CHECK(typeof(position)='integer' AND position>=0),
    created_at TEXT NOT NULL,
    UNIQUE(dataset_version_id, video_stream_id),
    UNIQUE(dataset_version_id, position)
);
CREATE INDEX ix_dataset_items_stream ON dataset_version_items(video_stream_id);

CREATE TABLE video_thumbnail_renders (
    id TEXT NOT NULL PRIMARY KEY,
    source_video_asset_id TEXT NOT NULL REFERENCES assets(id) ON DELETE RESTRICT,
    video_stream_id TEXT NOT NULL REFERENCES streams(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK(kind IN ('original','hand')),
    filename TEXT NOT NULL,
    thumbnail_asset_id TEXT REFERENCES assets(id) ON DELETE RESTRICT,
    base_thumbnail_id TEXT REFERENCES video_thumbnail_renders(id) ON DELETE RESTRICT,
    hand_normalization_id TEXT REFERENCES hand_pose_normalizations(id) ON DELETE RESTRICT,
    calibration_id TEXT REFERENCES camera_calibrations(id) ON DELETE RESTRICT,
    frame_index INTEGER NOT NULL CHECK(typeof(frame_index)='integer' AND frame_index=0),
    frame_pts INTEGER,
    time_base_num INTEGER,
    time_base_den INTEGER,
    width INTEGER CHECK(width>0),
    height INTEGER CHECK(height>0),
    image_transform_json TEXT NOT NULL CHECK(json_valid(image_transform_json)),
    render_key TEXT NOT NULL UNIQUE
      CHECK(length(render_key)=64 AND render_key NOT GLOB '*[^0-9a-f]*'),
    renderer_version TEXT NOT NULL CHECK(length(renderer_version)>0),
    status TEXT NOT NULL CHECK(status IN ('pending','running','ready','failed')),
    draw_state TEXT NOT NULL
      CHECK(draw_state IN ('not_applicable','pending','drawn','no_drawable_hand','failed')),
    error_code TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK(frame_pts IS NULL OR (time_base_num>0 AND time_base_den>0
      AND time_base_num IS NOT NULL AND time_base_den IS NOT NULL)),
    CHECK((time_base_num IS NULL AND time_base_den IS NULL)
      OR (time_base_num IS NOT NULL AND time_base_den IS NOT NULL
        AND time_base_num>0 AND time_base_den>0)),
    CHECK((kind='original' AND base_thumbnail_id IS NULL AND hand_normalization_id IS NULL
        AND calibration_id IS NULL AND draw_state='not_applicable')
      OR (kind='hand' AND base_thumbnail_id IS NOT NULL AND hand_normalization_id IS NOT NULL
        AND calibration_id IS NOT NULL AND draw_state<>'not_applicable')),
    CHECK(filename=source_video_asset_id || '_' || video_stream_id
      || CASE WHEN kind='hand' THEN '_hand' ELSE '' END || '.jpg'),
    CHECK(status<>'ready' OR (thumbnail_asset_id IS NOT NULL
      AND width IS NOT NULL AND height IS NOT NULL)),
    CHECK(status='ready' OR thumbnail_asset_id IS NULL),
    CHECK(kind<>'hand' OR status<>'ready' OR draw_state IN ('drawn','no_drawable_hand')),
    CHECK(status<>'failed' OR error_code IS NOT NULL)
);
CREATE INDEX ix_thumbnails_stream_kind ON video_thumbnail_renders(video_stream_id,kind,created_at);

CREATE TABLE video_preview_bindings (
    video_stream_id TEXT NOT NULL PRIMARY KEY REFERENCES streams(id) ON DELETE RESTRICT,
    base_thumbnail_id TEXT REFERENCES video_thumbnail_renders(id) ON DELETE RESTRICT,
    hand_thumbnail_id TEXT REFERENCES video_thumbnail_renders(id) ON DELETE RESTRICT,
    active_hand_normalization_id TEXT REFERENCES hand_pose_normalizations(id) ON DELETE RESTRICT,
    hand_has_predictions INTEGER NOT NULL DEFAULT 0 CHECK(hand_has_predictions IN (0,1)),
    generation INTEGER NOT NULL DEFAULT 0 CHECK(typeof(generation)='integer' AND generation>=0),
    updated_at TEXT NOT NULL,
    CHECK(active_hand_normalization_id IS NOT NULL
      OR (hand_thumbnail_id IS NULL AND hand_has_predictions=0))
);

-- Representative guards. Additional relationship/transition guards described in
-- the design document belong in the production migration, not in GET handlers.
CREATE TRIGGER thumbnail_identity_insert BEFORE INSERT ON video_thumbnail_renders
BEGIN
    SELECT CASE WHEN NOT EXISTS (
      SELECT 1 FROM streams WHERE id=NEW.video_stream_id
        AND asset_id=NEW.source_video_asset_id AND modality='rgb'
    ) THEN RAISE(ABORT,'thumbnail video identity mismatch') END;
END;

CREATE TRIGGER thumbnail_identity_update BEFORE UPDATE ON video_thumbnail_renders
BEGIN
    SELECT CASE WHEN NEW.source_video_asset_id<>OLD.source_video_asset_id
      OR NEW.video_stream_id<>OLD.video_stream_id OR NEW.kind<>OLD.kind
      OR NEW.filename<>OLD.filename OR NEW.render_key<>OLD.render_key
      OR NEW.frame_index<>OLD.frame_index OR NEW.renderer_version<>OLD.renderer_version
      OR NEW.base_thumbnail_id IS NOT OLD.base_thumbnail_id
      OR NEW.hand_normalization_id IS NOT OLD.hand_normalization_id
      OR NEW.calibration_id IS NOT OLD.calibration_id
    THEN RAISE(ABORT,'thumbnail request identity is immutable') END;
END;

CREATE TRIGGER thumbnail_ready_immutable BEFORE UPDATE ON video_thumbnail_renders
WHEN OLD.status='ready'
BEGIN
    SELECT RAISE(ABORT,'published thumbnail is immutable');
END;

"""


def guards() -> Iterator[str]:
    member = """NOT EXISTS (SELECT 1 FROM streams s JOIN recordings r ON r.id=s.recording_id
      JOIN source_revisions v ON v.id=s.source_revision_id
      WHERE s.id=NEW.video_stream_id AND s.modality='rgb'
      AND r.id=NEW.recording_id AND v.id=NEW.source_revision_id AND v.status='published')
      OR NOT EXISTS (SELECT 1 FROM dataset_versions v JOIN datasets d ON d.id=v.dataset_id
      WHERE v.id=NEW.dataset_version_id AND v.import_status='importing'
      AND d.deleted_at IS NULL)"""
    hand = """NEW.kind='hand' AND NOT EXISTS (
      SELECT 1 FROM hand_pose_normalizations n
      JOIN hand_pose_annotations a ON a.id=n.annotation_id
      JOIN assets v ON v.id=NEW.source_video_asset_id
      JOIN video_thumbnail_renders b ON b.id=NEW.base_thumbnail_id
      WHERE n.id=NEW.hand_normalization_id AND a.status='succeeded'
      AND a.video_stream_id=NEW.video_stream_id AND a.video_sha256=v.sha256
      AND a.calibration_id=NEW.calibration_id AND b.kind='original' AND b.status='ready'
      AND b.video_stream_id=NEW.video_stream_id
      AND b.source_video_asset_id=NEW.source_video_asset_id)"""
    binding = """(NEW.base_thumbnail_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM video_thumbnail_renders b WHERE b.id=NEW.base_thumbnail_id
      AND b.video_stream_id=NEW.video_stream_id AND b.kind='original' AND b.status='ready'))
      OR (NEW.active_hand_normalization_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM hand_pose_normalizations n JOIN hand_pose_annotations a
      ON a.id=n.annotation_id JOIN streams s ON s.id=a.video_stream_id
      JOIN assets v ON v.id=s.asset_id WHERE n.id=NEW.active_hand_normalization_id
      AND a.video_stream_id=NEW.video_stream_id AND a.status='succeeded'
      AND a.video_sha256=v.sha256))
      OR (NEW.hand_thumbnail_id IS NOT NULL AND NOT EXISTS (
      SELECT 1 FROM video_thumbnail_renders h WHERE h.id=NEW.hand_thumbnail_id
      AND h.kind='hand' AND h.status='ready' AND h.video_stream_id=NEW.video_stream_id
      AND h.hand_normalization_id=NEW.active_hand_normalization_id
      AND h.base_thumbnail_id=NEW.base_thumbnail_id))"""
    for operation in ("INSERT", "UPDATE"):
        for name, table, condition in (
            ("member_scope", "dataset_version_items", member),
            ("hand_preview_scope", "video_thumbnail_renders", hand),
            ("preview_binding_scope", "video_preview_bindings", binding),
        ):
            yield f"""CREATE TRIGGER {name}_{operation.lower()} BEFORE {operation} ON {table}
            WHEN {condition} BEGIN SELECT RAISE(ABORT,'gallery scope mismatch'); END"""
    for operation in ("INSERT", "UPDATE", "DELETE"):
        row = "OLD" if operation == "DELETE" else "NEW"
        yield f"""CREATE TRIGGER gallery_members_sealed_{operation.lower()}
        BEFORE {operation} ON dataset_version_items WHEN EXISTS (
        SELECT 1 FROM dataset_versions WHERE id={row}.dataset_version_id
        AND import_status='succeeded')
        BEGIN SELECT RAISE(ABORT,'dataset version is sealed'); END"""
    yield """CREATE TRIGGER gallery_member_identity BEFORE UPDATE ON dataset_version_items
      BEGIN SELECT RAISE(ABORT,'dataset membership is immutable'); END"""
    yield """CREATE TRIGGER gallery_version_sealed BEFORE UPDATE ON dataset_versions
      WHEN OLD.import_status='succeeded'
      BEGIN SELECT RAISE(ABORT,'dataset version is sealed'); END"""
    yield """CREATE TRIGGER gallery_version_identity BEFORE UPDATE ON dataset_versions
      WHEN NEW.id<>OLD.id OR NEW.dataset_id<>OLD.dataset_id OR NEW.version_no<>OLD.version_no
      OR NEW.created_at<>OLD.created_at
      BEGIN SELECT RAISE(ABORT,'dataset version identity is immutable'); END"""
    yield """CREATE TRIGGER gallery_version_publish BEFORE UPDATE ON dataset_versions
      WHEN NEW.import_status='succeeded' AND (NEW.total_count<=0
        OR NEW.completed_count<>NEW.total_count OR NEW.total_count<>(
          SELECT count(*) FROM dataset_version_items WHERE dataset_version_id=NEW.id)
        OR EXISTS (SELECT 1 FROM dataset_version_items i
          LEFT JOIN video_preview_bindings p ON p.video_stream_id=i.video_stream_id
          LEFT JOIN video_thumbnail_renders r ON r.id=p.base_thumbnail_id
          WHERE i.dataset_version_id=NEW.id AND (r.id IS NULL OR r.status<>'ready')))
      BEGIN SELECT RAISE(ABORT,'dataset requires complete members and first-frame previews'); END"""
    for operation in ("INSERT", "UPDATE"):
        yield f"""CREATE TRIGGER gallery_image_asset_{operation.lower()}
          BEFORE {operation} ON video_thumbnail_renders
          WHEN NEW.status='ready' AND NOT EXISTS (SELECT 1 FROM assets
            WHERE id=NEW.thumbnail_asset_id AND media_type='image/jpeg' AND managed=1)
          BEGIN SELECT RAISE(ABORT,'thumbnail must reference a managed JPEG asset'); END"""
    yield """CREATE INDEX ix_hand_gallery_stream
      ON hand_pose_annotations(video_stream_id,created_at,id)"""
    yield """CREATE TRIGGER gallery_preview_no_delete BEFORE DELETE ON video_thumbnail_renders
      WHEN OLD.status='ready' BEGIN SELECT RAISE(ABORT,'thumbnail history is immutable'); END"""
    yield """CREATE TRIGGER gallery_generation BEFORE UPDATE ON video_preview_bindings
      WHEN NEW.video_stream_id<>OLD.video_stream_id OR NEW.generation<OLD.generation
      OR (NEW.active_hand_normalization_id IS NOT OLD.active_hand_normalization_id
        AND NEW.generation<=OLD.generation)
      BEGIN SELECT RAISE(ABORT,'invalid preview generation'); END"""


def statements() -> Iterator[str]:
    pending = ""
    for line in SQL.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise ValueError("incomplete gallery migration")
    yield from guards()
