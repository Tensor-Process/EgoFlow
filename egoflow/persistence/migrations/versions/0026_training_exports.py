"""Record immutable deliveries independently of dataset membership and branch history."""

from alembic import op

revision = "0026_training_exports"
down_revision = "0025_action_samples"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE training_exports(
        id TEXT PRIMARY KEY NOT NULL,
        dataset_id TEXT NOT NULL REFERENCES datasets(id),
        release_id TEXT NOT NULL REFERENCES dataset_releases(id),
        source_release_id TEXT NOT NULL REFERENCES dataset_releases(id),
        request_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        receipt TEXT NOT NULL CHECK(json_valid(receipt)),
        created_at TEXT NOT NULL,
        UNIQUE(dataset_id,request_id)
    ) STRICT""")
    op.execute("CREATE INDEX training_export_history ON training_exports(release_id,created_at)")
    op.execute("""CREATE TRIGGER training_export_scope BEFORE INSERT ON training_exports
        WHEN NOT EXISTS (
          SELECT 1 FROM dataset_releases r JOIN dataset_releases s ON s.dataset_id=r.dataset_id
          WHERE r.dataset_id=NEW.dataset_id AND r.id=NEW.release_id AND s.id=NEW.source_release_id
            AND json_extract(NEW.receipt,'$.id')=NEW.id
            AND json_extract(NEW.receipt,'$.snapshot_id')=s.snapshot_id
            AND json_extract(NEW.receipt,'$.release_id')=r.id
            AND json_extract(NEW.receipt,'$.source_release_id')=s.id
        ) BEGIN SELECT RAISE(ABORT,'invalid delivery source'); END""")
    op.execute("""CREATE TRIGGER sealed_update_training_exports BEFORE UPDATE ON training_exports
        BEGIN SELECT RAISE(ABORT,'immutable delivery'); END""")
    op.execute("""CREATE TRIGGER sealed_delete_training_exports BEFORE DELETE ON training_exports
        WHEN EXISTS(SELECT 1 FROM datasets WHERE id=OLD.dataset_id)
        BEGIN SELECT RAISE(ABORT,'immutable delivery'); END""")


def downgrade() -> None:
    raise RuntimeError("restore a verified backup to preserve deliveries")
