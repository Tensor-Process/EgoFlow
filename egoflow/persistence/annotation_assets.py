"""Content-addressed annotation files; publication never overwrites an existing file."""

import os
import shutil
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from egoflow.connectors.storage.local import inspect_asset, verified_open
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.contracts import Asset
from egoflow.persistence import catalog_v1 as db


def publish_file(settings: LocalStorageConfig, source: Path, media_type: str) -> Asset:
    now = datetime.now(UTC)
    identity = inspect_asset(source, media_type, now)
    root = settings.assets_directory / "annotations" / identity.sha256[:2]
    root.mkdir(parents=True, exist_ok=True)
    target = root / identity.sha256
    with NamedTemporaryFile(dir=root, delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            with verified_open(identity) as handle:
                shutil.copyfileobj(handle, temporary)
            temporary.flush()
            os.fsync(temporary.fileno())
            try:
                os.link(temporary_path, target)
            except FileExistsError:
                pass
        finally:
            temporary_path.unlink(missing_ok=True)
    result = inspect_asset(target, media_type, now).model_copy(update={"managed": True})
    if result.sha256 != identity.sha256:
        raise ValueError("annotation asset identity mismatch")
    return result


def register_asset(connection: Connection, asset: Asset) -> None:
    now = datetime.now(UTC).isoformat()
    connection.execute(
        insert(db.assets)
        .values(
            id=str(asset.id),
            created_at=asset.created_at.isoformat(),
            uri=asset.uri,
            media_type=asset.media_type,
            sha256=asset.sha256,
            size_bytes=asset.size_bytes,
            managed=int(asset.managed),
            license_json=asset.license.model_dump(mode="json"),
            storage_kind="local",
            availability="available",
            updated_at=now,
            last_verified_at=now,
        )
        .on_conflict_do_nothing(index_elements=["id"])
    )


def get_asset(connection: Connection, asset_id: str) -> Asset:
    row = connection.execute(select(db.assets).where(db.assets.c.id == asset_id)).mappings().one()
    return Asset.model_validate(
        {key: row[key] for key in ("id", "created_at", "uri", "media_type", "sha256", "size_bytes")}
        | {"managed": bool(row["managed"]), "license": row["license_json"]}
    )
