"""来源目录应用服务：发布固定清单、幂等导入及从 SQLite 还原读取契约。

文件哈希和元数据产物写入在写事务外完成；SQLite 只串行登记目录并封存。
进程重启后从数据库和固定文件重建契约，不依赖探测器的内存对象。
"""

import hashlib
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID

from pydantic import BaseModel, JsonValue
from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.sqlite import insert

from egoflow.connectors.contracts import (
    FieldMapping,
    PublishedSourceRevision,
    SourceManifest,
    SourceSpec,
)
from egoflow.connectors.sources.local import inspect_source, validate_source
from egoflow.connectors.storage.local import inspect_asset, verified_open
from egoflow.core.contracts import Entity, canonical_json, content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.contracts import Asset
from egoflow.persistence import catalog_v1 as db
from egoflow.persistence.sqlite import metadata_engine, require_current_schema


class CatalogConflict(ValueError):
    """身份冲突、重复草稿或并发发布无法在有限次数内完成。"""


class _RetryPublication(Exception):
    """元数据产物生成期间来源版本号被其他发布者占用，可重新生成后再尝试。"""


def import_fingerprint(manifest: SourceManifest) -> str:
    """计算内容指纹：忽略探测器分配的实体 ID、创建时间与草稿版本号。

    UUID 外键替换为资产内容/本地位置、recording native_id、stream 名称等稳定身份。
    扩展 JSON 的普通 id/created_at 键不删除；它们仍是有效来源数据。
    """
    aliases = {manifest.id: "revision", manifest.source.id: "source"}
    aliases.update({asset.id: f"asset:{asset.uri}#{asset.sha256}" for asset in manifest.assets})
    records = {record.id: record.native_id for record in manifest.recordings}
    aliases.update({key: f"recording:{native}" for key, native in records.items()})
    aliases.update(
        {
            item.id: f"episode:{records[item.recording_id]}:{item.native_id}"
            for item in manifest.episodes
        }
    )
    aliases.update(
        {item.id: f"stream:{records[item.recording_id]}:{item.name}" for item in manifest.streams}
    )

    def semantic(value: Any) -> JsonValue:
        if isinstance(value, UUID):
            return aliases.get(value, str(value))
        if isinstance(value, BaseModel):
            fields = {
                key: semantic(getattr(value, key))
                for key in type(value).model_fields
                if not (isinstance(value, Entity) and key in ("id", "created_at"))
                and not (isinstance(value, SourceManifest) and key == "revision_no")
            }
            # 适配器的显式映射语法包含平台 stream UUID；只规范化这个已定义的引用，
            # 不改写来源标签或扩展 JSON 中恰好长得像 UUID 的普通文本。
            if isinstance(value, FieldMapping) and value.target_field.startswith("stream:"):
                reference, separator, suffix = value.target_field.removeprefix("stream:").partition(
                    ":"
                )
                try:
                    identifier = UUID(reference)
                except ValueError:
                    pass
                else:
                    if separator and identifier in aliases:
                        fields["target_field"] = f"stream:{aliases[identifier]}:{suffix}"
            return fields
        if isinstance(value, (tuple, list)):
            return [semantic(item) for item in value]
        if isinstance(value, dict):
            return {key: semantic(item) for key, item in value.items()}
        return cast(JsonValue, value)

    return content_digest(semantic(manifest))


def _payload(model: BaseModel) -> dict[str, Any]:
    """生成 JSON 安全值，不将 UUID/datetime 对象直接交给数据库 JSON 编码器。"""
    return model.model_dump(mode="json")


def _artifact(settings: LocalStorageConfig, body: JsonValue, category: str) -> Asset:
    """原子写入内容寻址的小型元数据产物；已存在的内容必须完全相同。"""
    data = canonical_json(body).encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    directory = settings.assets_directory / "catalog" / category
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{digest}.json"
    # 先完整写入临时文件再 hard-link 到目标；并发者不会读到半个 JSON，也不覆盖旧文件。
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        try:
            os.link(temporary, target)
        except FileExistsError:
            if target.read_bytes() != data:
                raise CatalogConflict(f"metadata artifact has changed: {target}") from None
    finally:
        temporary.unlink(missing_ok=True)
    # 先同步目录项再提交数据库引用，避免只 fsync 文件内容而未持久化目标文件名。
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    asset = inspect_asset(target, "application/json", datetime.now(UTC))
    if asset.sha256 != digest:
        raise CatalogConflict("metadata artifact changed while being registered")
    return asset.model_copy(update={"managed": True})


class SourceCatalog:
    """同一项目的目录服务；构造不隐式初始化或升级数据库，用完调用 close。"""

    def __init__(self, settings: LocalStorageConfig):
        self.settings = settings
        self.engine = metadata_engine(settings)

    def close(self) -> None:
        """释放引擎资源，不删除数据库或产物。"""
        self.engine.dispose()

    def import_source(self, spec: SourceSpec, *, actor: str) -> PublishedSourceRevision:
        """共享两类探测器，验证清单后发布；原始视频/HDF5 始终只读。"""
        return self.publish(validate_source(inspect_source(spec)), actor=actor)

    def publish(self, manifest: SourceManifest, *, actor: str) -> PublishedSourceRevision:
        """校验实际内容、有限重试版本号竞争，在单个写事务中发布完整来源。

        相同来源和内容指纹返回原发布版本。配置/映射/组件变化创建新版本。
        失败不会留下半个已发布来源；事务外产物可能暂时未被引用，暂不自动回收。
        """
        if not actor.strip():
            raise ValueError("actor must not be empty")
        manifest = SourceManifest.model_validate_json(manifest.model_dump_json())
        # 首先核对实际文件，即使之后命中幂等导入，也不能接受已变化的同一路径内容。
        for asset in manifest.assets:
            with verified_open(asset):
                pass
        fingerprint = import_fingerprint(manifest)
        for _ in range(3):
            with self.engine.connect() as connection:
                require_current_schema(connection)
                existing = self._existing(connection, manifest.source.id, fingerprint)
                if existing is not None:
                    return self._load(connection, existing)
                number = self._next_revision(connection, manifest.source.id)
            current = SourceManifest.model_validate(
                manifest.model_copy(update={"revision_no": number}).model_dump()
            )
            manifest_asset = _artifact(self.settings, _payload(current), "manifests")
            report_asset = _artifact(
                self.settings,
                {
                    "kind": "source_integrity_v1",
                    "manifest_sha256": manifest_asset.sha256,
                    "checks": [
                        {"asset_id": str(a.id), "sha256": a.sha256, "size_bytes": a.size_bytes}
                        for a in current.assets
                    ],
                    "scope": "contract graph and file content identity; not full quality approval",
                },
                "reports",
            )
            try:
                with self.engine.begin() as connection:
                    source = _payload(current.source)
                    now = datetime.now(UTC).isoformat()
                    # 首条写语句先取得 SQLite 写锁，再读取版本号，避免读后升级写事务的竞态。
                    connection.execute(
                        insert(db.sources)
                        .values(
                            id=source["id"],
                            created_at=source["created_at"],
                            name=source["name"],
                            kind=source["kind"],
                            adapter_name=source["adapter_name"],
                            origin_uri=source["origin_uri"],
                            external_dataset_id=source["external_dataset_id"],
                            extensions_json=source["extensions"],
                            created_by=actor,
                            updated_at=now,
                        )
                        .on_conflict_do_nothing(index_elements=["id"])
                    )
                    # 事务内不能先查版本：WAL 读快照再升级为写者可能立即 SQLITE_BUSY_SNAPSHOT。
                    # 外部预检已通过；取得写锁后再核对一次，失败仍回滚首条写入。
                    require_current_schema(connection)
                    registered = (
                        connection.execute(
                            select(db.sources).where(db.sources.c.id == source["id"])
                        )
                        .mappings()
                        .one()
                    )
                    if any(
                        registered[key] != source[key]
                        for key in ("kind", "adapter_name", "origin_uri")
                    ):
                        raise CatalogConflict("source ID is already used by a different source")
                    existing = self._existing(connection, current.source.id, fingerprint)
                    if existing is not None:
                        return self._load(connection, existing)
                    if self._next_revision(connection, current.source.id) != number:
                        raise _RetryPublication
                    connection.execute(
                        db.sources.update()
                        .where(db.sources.c.id == source["id"])
                        .values(
                            name=source["name"],
                            external_dataset_id=source["external_dataset_id"],
                            extensions_json=source["extensions"],
                            updated_at=now,
                        )
                    )
                    self._store(
                        connection, current, fingerprint, manifest_asset, report_asset, now, actor
                    )
                return self.get(current.id)
            except _RetryPublication:
                continue
        raise CatalogConflict("source changed during three publication attempts; retry explicitly")

    @staticmethod
    def _next_revision(connection: Connection, source_id: UUID) -> int:
        """返回下一个来源内版本号；最终登记时必须在写锁下重新核对。"""
        return (
            int(
                connection.execute(
                    select(func.coalesce(func.max(db.source_revisions.c.revision_no), 0)).where(
                        db.source_revisions.c.source_id == str(source_id)
                    )
                ).scalar_one()
            )
            + 1
        )

    @staticmethod
    def _existing(connection: Connection, source_id: UUID, fingerprint: str) -> str | None:
        """相同指纹只能复用已发布结果，不接管其他操作留下的草稿。"""
        row = connection.execute(
            select(db.source_revisions.c.id, db.source_revisions.c.status).where(
                db.source_revisions.c.source_id == str(source_id),
                db.source_revisions.c.fingerprint == fingerprint,
            )
        ).first()
        if row is None:
            return None
        if row.status != "published":
            raise CatalogConflict("matching fingerprint belongs to an unpublished revision")
        return str(row.id)

    @staticmethod
    def _asset(connection: Connection, asset: Asset, now: str) -> None:
        """资产按平台 ID 复用；同一 ID 不允许悄悄替换内容身份。"""
        data = _payload(asset)
        values = {
            key: data[key]
            for key in ("id", "created_at", "uri", "media_type", "sha256", "size_bytes")
        }
        values.update(
            managed=int(asset.managed),
            license_json=data["license"],
            storage_kind="local",
            availability="available",
            updated_at=now,
            last_verified_at=now,
        )
        connection.execute(
            insert(db.assets).values(**values).on_conflict_do_nothing(index_elements=["id"])
        )
        row = (
            connection.execute(select(db.assets).where(db.assets.c.id == str(asset.id)))
            .mappings()
            .one()
        )
        for key in ("sha256", "size_bytes", "media_type", "managed", "license_json"):
            if row[key] != values[key]:
                raise CatalogConflict(f"asset ID conflicts with stored identity: {asset.id}")

    def _store(
        self,
        connection: Connection,
        manifest: SourceManifest,
        fingerprint: str,
        manifest_asset: Asset,
        report: Asset,
        now: str,
        actor: str,
    ) -> None:
        """登记关系图后依次 validated/published，失败时整个目录事务回滚。"""
        data = _payload(manifest)
        for asset in (*manifest.assets, manifest_asset, report):
            self._asset(connection, asset, now)
        connection.execute(
            db.source_revisions.insert().values(
                id=str(manifest.id),
                created_at=data["created_at"],
                source_id=str(manifest.source.id),
                revision_no=manifest.revision_no,
                schema_version=manifest.schema_version,
                upstream_revision=manifest.upstream_revision,
                fingerprint=fingerprint,
                status="building",
                source_snapshot_json=data["source"],
                spec_json=data["spec"],
                components_json=data["components"],
                mapping_json=data["mapping"],
                capabilities_json=data["capabilities"],
                issues_json=data["issues"],
                manifest_asset_id=str(manifest_asset.id),
                validation_report_asset_id=str(report.id),
                manifest_sha256=manifest_asset.sha256,
                created_by=actor,
            )
        )
        asset_by_id = {asset.id: (index, asset) for index, asset in enumerate(manifest.assets)}
        for index, binding in enumerate(manifest.bindings):
            asset_index, asset = asset_by_id[binding.asset_id]
            connection.execute(
                db.source_revision_assets.insert().values(
                    source_revision_id=str(manifest.id),
                    asset_id=str(asset.id),
                    position=index,
                    asset_position=asset_index,
                    created_at=now,
                    roles_json=list(binding.roles),
                    native_paths_json=list(binding.native_paths),
                    asset_snapshot_json=_payload(asset),
                )
            )
        for index, item in enumerate(data["recordings"]):
            connection.execute(
                db.recordings.insert().values(
                    **{
                        key: item[key]
                        for key in (
                            "id",
                            "created_at",
                            "source_revision_id",
                            "native_id",
                            "name",
                            "primary_video_asset_id",
                            "duration_us",
                            "original_split",
                        )
                    },
                    position=index,
                    timeline_json=item["timeline"],
                    extensions_json=item["extensions"],
                )
            )
        for index, item in enumerate(data["episodes"]):
            connection.execute(
                db.episodes.insert().values(
                    **{
                        key: item[key]
                        for key in (
                            "id",
                            "created_at",
                            "recording_id",
                            "native_id",
                            "origin",
                            "original_split",
                        )
                    },
                    source_revision_id=str(manifest.id),
                    position=index,
                    **item["interval"],
                    extensions_json=item["extensions"],
                )
            )
        for index, item in enumerate(data["streams"]):
            connection.execute(
                db.streams.insert().values(
                    **{
                        key: item[key]
                        for key in (
                            "id",
                            "created_at",
                            "recording_id",
                            "asset_id",
                            "name",
                            "modality",
                            "sample_count",
                        )
                    },
                    source_revision_id=str(manifest.id),
                    position=index,
                    locator_json=item["locator"],
                    time_json=item["time"],
                    semantics_json=item["semantics"],
                    field_schema_json=item["fields"],
                )
            )
        revision = db.source_revisions.c.id == str(manifest.id)
        stored = connection.execute(select(db.source_revisions).where(revision)).mappings().one()
        if _payload(self._reconstruct(connection, stored)) != data:
            raise CatalogConflict("catalog roundtrip differs before publication")
        connection.execute(db.source_revisions.update().where(revision).values(status="validated"))
        connection.execute(
            db.source_revisions.update()
            .where(revision)
            .values(status="published", published_at=now)
        )

    def get(self, revision_id: UUID | str) -> PublishedSourceRevision:
        """读回指定发布版本，重建契约并核对固定文件与摘要；不自动读取最新版本。"""
        with self.engine.connect() as connection:
            require_current_schema(connection)
            return self._load(connection, str(revision_id))

    def list_revisions(self, source_id: UUID | None = None) -> list[dict[str, Any]]:
        """仅列出已发布目录，按来源及版本排序；草稿不对读取服务可见。"""
        query = select(
            db.source_revisions.c.id,
            db.source_revisions.c.source_id,
            db.source_revisions.c.revision_no,
            db.source_revisions.c.published_at,
        ).where(db.source_revisions.c.status == "published")
        if source_id is not None:
            query = query.where(db.source_revisions.c.source_id == str(source_id))
        with self.engine.connect() as connection:
            require_current_schema(connection)
            return [
                dict(row)
                for row in connection.execute(
                    query.order_by(
                        db.source_revisions.c.source_id, db.source_revisions.c.revision_no
                    )
                ).mappings()
            ]

    @staticmethod
    def _load(connection: Connection, revision_id: str) -> PublishedSourceRevision:
        """从各目录表重建清单，并与实际发布文件逐字节比较，发现漂移即报错。"""
        row = (
            connection.execute(
                select(db.source_revisions).where(
                    db.source_revisions.c.id == revision_id,
                    db.source_revisions.c.status == "published",
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            raise KeyError(f"published source revision not found: {revision_id}")

        manifest = SourceCatalog._reconstruct(connection, row)
        for key in ("manifest_asset_id", "validation_report_asset_id"):
            asset_row = (
                connection.execute(select(db.assets).where(db.assets.c.id == row[key]))
                .mappings()
                .one()
            )
            asset = Asset.model_validate(
                {
                    name: asset_row[name]
                    for name in (
                        "id",
                        "created_at",
                        "uri",
                        "media_type",
                        "sha256",
                        "size_bytes",
                        "managed",
                    )
                }
                | {"license": asset_row["license_json"], "managed": bool(asset_row["managed"])}
            )
            with verified_open(asset) as handle:
                artifact = json.load(handle)
            if key == "manifest_asset_id":
                if artifact != _payload(manifest) or asset.sha256 != row["manifest_sha256"]:
                    raise CatalogConflict("stored catalog does not match its immutable manifest")
            elif artifact.get("manifest_sha256") != row["manifest_sha256"]:
                raise CatalogConflict("validation report does not match manifest")
        return PublishedSourceRevision(
            manifest=manifest,
            manifest_asset_id=row["manifest_asset_id"],
            validation_report_asset_id=row["validation_report_asset_id"],
            manifest_sha256=row["manifest_sha256"],
        )

    @staticmethod
    def _reconstruct(connection: Connection, row: Any) -> SourceManifest:
        """在发布前及读取时共用同一关系图还原逻辑，防止存储映射丢失字段。"""
        revision_id = row["id"]

        def rows(table: Any) -> list[dict[str, Any]]:
            return [
                dict(item)
                for item in connection.execute(
                    select(table)
                    .where(table.c.source_revision_id == revision_id)
                    .order_by(table.c.position)
                ).mappings()
            ]

        bindings = rows(db.source_revision_assets)
        body = {
            "id": row["id"],
            "created_at": row["created_at"],
            "source": row["source_snapshot_json"],
            "schema_version": row["schema_version"],
            "revision_no": row["revision_no"],
            "upstream_revision": row["upstream_revision"],
            "spec": row["spec_json"],
            "components": row["components_json"],
            "mapping": row["mapping_json"],
            "capabilities": row["capabilities_json"],
            "issues": row["issues_json"],
            "assets": [
                item["asset_snapshot_json"]
                for item in sorted(bindings, key=lambda item: item["asset_position"])
            ],
            "bindings": [
                {
                    "source_revision_id": revision_id,
                    "asset_id": item["asset_id"],
                    "roles": item["roles_json"],
                    "native_paths": item["native_paths_json"],
                }
                for item in bindings
            ],
            "recordings": [
                {
                    **{
                        key: item[key]
                        for key in (
                            "id",
                            "created_at",
                            "source_revision_id",
                            "native_id",
                            "name",
                            "primary_video_asset_id",
                            "duration_us",
                            "original_split",
                        )
                    },
                    "timeline": item["timeline_json"],
                    "extensions": item["extensions_json"],
                }
                for item in rows(db.recordings)
            ],
            "episodes": [
                {
                    **{
                        key: item[key]
                        for key in (
                            "id",
                            "created_at",
                            "recording_id",
                            "native_id",
                            "origin",
                            "original_split",
                        )
                    },
                    "interval": {"start_us": item["start_us"], "end_us": item["end_us"]},
                    "extensions": item["extensions_json"],
                }
                for item in rows(db.episodes)
            ],
            "streams": [
                {
                    **{
                        key: item[key]
                        for key in (
                            "id",
                            "created_at",
                            "recording_id",
                            "asset_id",
                            "name",
                            "modality",
                            "sample_count",
                        )
                    },
                    "locator": item["locator_json"],
                    "time": item["time_json"],
                    "semantics": item["semantics_json"],
                    "fields": item["field_schema_json"],
                }
                for item in rows(db.streams)
            ],
        }
        return SourceManifest.model_validate(body)
