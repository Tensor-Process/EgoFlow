"""清洗 SQL 适配器：短事务保存执行证据、原子发布机器决定及分页读回。"""

import time
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Connection, case, func, or_, select, text
from sqlalchemy.engine import RowMapping

from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.cleaned_contracts import CleanedBatchError, CleanedVideoPage, CleanedVideoRef
from egoflow.datasets.contracts import Asset
from egoflow.operators.cleaning import (
    POLICY_VERSION,
    CleaningConfig,
    CleaningDecision,
    CleaningItem,
)
from egoflow.persistence import catalog_v1 as catalog_db
from egoflow.persistence import cleaning_v1 as db
from egoflow.persistence import quality_v1 as quality_db
from egoflow.persistence.sqlite import metadata_engine, require_current_schema


def _now() -> str:
    return datetime.now(UTC).isoformat()


class CleaningRepository:
    """SQL 是本模块的实现细节；调用者负责在恢复和领取期间持有执行器锁。"""

    def __init__(self, settings: LocalStorageConfig):
        self.engine = metadata_engine(settings)
        with self.engine.connect() as connection:
            require_current_schema(connection)

    def close(self) -> None:
        self.engine.dispose()

    def requires_task_controls(self, batch_id: str) -> bool:
        """A version task owns this batch or currently reserves the cleaning slot."""
        with self.engine.connect() as connection:
            task_schema = connection.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name='cleaning_tasks'")
            ).first()
            return bool(
                task_schema
                and connection.execute(
                    text("SELECT id FROM cleaning_tasks WHERE batch_id=:id OR status='running'"),
                    {"id": batch_id},
                ).first()
            )

    def create(self, root: Path, base: Path, paths: list[Path], config: CleaningConfig) -> str:
        """把固定路径清单与配置在同一事务内登记；不负责扫描视频。"""
        batch_id = str(uuid4())
        with self.engine.begin() as connection:
            connection.execute(
                db.batches.insert().values(
                    id=batch_id,
                    root_path=str(root),
                    config_json=config.model_dump(mode="json"),
                    config_sha256=content_digest(config.model_dump(mode="json")),
                    policy_version=POLICY_VERSION,
                    created_at=_now(),
                    status="queued",
                    total=len(paths),
                )
            )
            connection.execute(
                db.items.insert(),
                [
                    {
                        "id": str(uuid4()),
                        "batch_id": batch_id,
                        "position": i,
                        "path": str(path),
                        "relative_path": path.relative_to(base).as_posix(),
                        "adapter": "egodex" if path.with_suffix(".hdf5").is_file() else "raw_video",
                        "status": "pending",
                        "attempts": 0,
                    }
                    for i, path in enumerate(paths)
                ],
            )
        return batch_id

    def start_batch(self, batch_id: str) -> None:
        """持有 OS 锁后封存遗留扫描，再把未完成成员恢复为 pending。"""
        with self.engine.begin() as connection:
            stale: Sequence[str | None] = (
                connection.execute(
                    select(db.items.c.scan_id).where(
                        db.items.c.batch_id == batch_id, db.items.c.status == "running"
                    )
                )
                .scalars()
                .all()
            )
            for scan_id in stale:
                if scan_id:
                    scan: str = connection.execute(
                        select(quality_db.scans.c.status).where(quality_db.scans.c.id == scan_id)
                    ).scalar_one()
                    if scan == "running":
                        # 已有 scan_id 的旧扫描先封存为失败，保留其临时采样证据。
                        # 恢复时为这条视频新建扫描，不在旧 scan 上继续追加数据。
                        connection.execute(
                            quality_db.scans.update()
                            .where(quality_db.scans.c.id == scan_id)
                            .values(
                                status="failed",
                                error_code="WORKER_INTERRUPTED",
                                error_message="cleaning worker stopped",
                                finished_at=_now(),
                            )
                        )
            # 仅把非终态的 running 成员退回待处理；终态成员不会被重新打开。
            connection.execute(
                db.items.update()
                .where(db.items.c.batch_id == batch_id, db.items.c.status == "running")
                .values(status="pending")
            )
            connection.execute(
                db.batches.update()
                .where(db.batches.c.id == batch_id)
                .values(status="running", finished_at=None)
            )

    def next_pending(self, batch_id: str) -> CleaningItem | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(db.items)
                    .where(db.items.c.batch_id == batch_id, db.items.c.status == "pending")
                    .order_by(db.items.c.position)
                    .limit(1)
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return CleaningItem(
            id=row["id"],
            batch_id=row["batch_id"],
            path=Path(row["path"]),
            adapter=row["adapter"],
            sha256=row["sha256"],
        )

    def mark_running(self, item_id: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                db.items.update()
                .where(db.items.c.id == item_id)
                .values(status="running", started_at=_now())
            )

    def complete_batch(self, batch_id: str) -> None:
        """只判断成员是否都有终态，不把执行完成解释为质量全部通过。"""
        with self.engine.begin() as connection:
            remaining = connection.execute(
                select(func.count())
                .select_from(db.items)
                .where(
                    db.items.c.batch_id == batch_id,
                    db.items.c.status.in_(["pending", "running"]),
                )
            ).scalar_one()
            # completed 表示所有成员已有终态，不表示所有视频都质量合格。
            # 有界试跑后仍有 pending 成员时保持 queued，等待下一次 work。
            connection.execute(
                db.batches.update()
                .where(db.batches.c.id == batch_id)
                .values(
                    status="queued" if remaining else "completed",
                    finished_at=None if remaining else _now(),
                )
            )

    def interrupt_batch(self, batch_id: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                db.batches.update().where(db.batches.c.id == batch_id).values(status="interrupted")
            )

    def record_attempt(self, item_id: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                db.items.update()
                .where(db.items.c.id == item_id)
                .values(attempts=db.items.c.attempts + 1)
            )

    def record_identity(self, item_id: str, sha256: str) -> None:
        with self.engine.begin() as connection:
            connection.execute(
                db.items.update().where(db.items.c.id == item_id).values(sha256=sha256)
            )

    def find_keeper(self, batch_id: str, sha256: str) -> str | None:
        with self.engine.connect() as connection:
            keeper: str | None = connection.execute(
                select(db.items.c.id)
                .where(
                    db.items.c.batch_id == batch_id,
                    db.items.c.status == "accepted",
                    db.items.c.sha256 == sha256,
                )
                .order_by(db.items.c.position)
                .limit(1)
            ).scalar_one_or_none()
        return keeper

    def interval_summary(self, scan_id: str) -> list[dict[str, Any]]:
        """按原因聚合最长连续异常时长，另计时间未知区间，避免 MAX 忽略 NULL。"""
        with self.engine.connect() as connection:
            intervals = [
                dict(row)
                for row in connection.execute(
                    select(
                        quality_db.findings.c.reason,
                        func.max(
                            quality_db.findings.c.end_us - quality_db.findings.c.start_us
                        ).label("max_duration_us"),
                        func.sum(
                            case((quality_db.findings.c.start_us.is_(None), 1), else_=0)
                        ).label("unknown_count"),
                    )
                    .where(quality_db.findings.c.scan_id == scan_id)
                    .group_by(quality_db.findings.c.reason)
                ).mappings()
            ]
        return intervals

    def link_scan(self, item_id: str, scan_id: str) -> None:
        # 保存本成员最近一次扫描的引用；较早扫描本身仍留在 quality_scans 中。
        with self.engine.begin() as connection:
            connection.execute(
                db.items.update().where(db.items.c.id == item_id).values(scan_id=scan_id)
            )

    def finish(self, item_id: str, decision: CleaningDecision, started: float) -> None:
        """原子发布决定；调用者必须把提交放在原有重试范围内。"""
        extra: dict[str, Any] = {}
        if decision.keeper_id is not None:
            extra["keeper_id"] = decision.keeper_id
        if decision.error_message is not None or decision.status == "error":
            extra["error_message"] = decision.error_message
        # 原因和终态在同一事务内发布，避免前端读到“已排除但没有原因”的半套结果。
        with self.engine.begin() as connection:
            if decision.reasons:
                # 数据库只允许向 running 成员追加原因，所以必须先插原因、再封存终态。
                connection.execute(
                    db.reasons.insert(),
                    [{"item_id": item_id, "code": code} for code in sorted(set(decision.reasons))],
                )
            connection.execute(
                db.items.update()
                .where(db.items.c.id == item_id)
                .values(
                    status=decision.status,
                    finished_at=_now(),
                    elapsed_seconds=time.monotonic() - started,
                    **extra,
                )
            )

    def batch(self, batch_id: str) -> dict[str, Any]:
        # 统计来自成员和原因表，不另存一组可能与实际结果脱节的计数器。
        # 同一视频可有多个标签，reason_counts 相加不等于被排除的视频数。
        with self.engine.connect() as connection:
            row = (
                connection.execute(select(db.batches).where(db.batches.c.id == batch_id))
                .mappings()
                .first()
            )
            if row is None:
                raise KeyError(batch_id)
            counts: dict[str, int] = dict(
                connection.execute(
                    select(db.items.c.status, func.count())
                    .where(db.items.c.batch_id == batch_id)
                    .group_by(db.items.c.status)
                ).all()
            )
            tags = [
                dict(r)
                for r in connection.execute(
                    select(db.reasons.c.code, func.count().label("count"))
                    .join(db.items, db.items.c.id == db.reasons.c.item_id)
                    .where(db.items.c.batch_id == batch_id)
                    .group_by(db.reasons.c.code)
                ).mappings()
            ]
            return {**dict(row), "counts": counts, "reason_counts": tags}

    def batches(self) -> list[dict[str, Any]]:
        with self.engine.connect() as connection:
            ids: Sequence[str] = (
                connection.execute(
                    select(db.batches.c.id).order_by(db.batches.c.created_at.desc()).limit(100)
                )
                .scalars()
                .all()
            )
        return [self.batch(batch_id) for batch_id in ids]

    @staticmethod
    def _ready_batch(connection: Connection, batch_id: str) -> RowMapping:
        batch = (
            connection.execute(select(db.batches).where(db.batches.c.id == batch_id))
            .mappings()
            .first()
        )
        if batch is None:
            raise CleanedBatchError("BATCH_NOT_FOUND", batch_id)
        if batch["status"] != "completed":
            raise CleanedBatchError("BATCH_NOT_COMPLETE", "only completed batches can be consumed")
        membership = (
            connection.execute(
                select(
                    func.count().label("members"),
                    func.min(db.items.c.position).label("first"),
                    func.max(db.items.c.position).label("last"),
                    func.sum(
                        case((db.items.c.status.in_(["pending", "running"]), 1), else_=0)
                    ).label("unfinished"),
                ).where(db.items.c.batch_id == batch_id)
            )
            .mappings()
            .one()
        )
        if (
            membership["members"] != batch["total"]
            or membership["first"] != 0
            or membership["last"] != batch["total"] - 1
            or membership["unfinished"]
            or batch["finished_at"] is None
        ):
            raise CleanedBatchError("INVALID_CLEANED_BATCH", "batch membership is incomplete")
        invalid = connection.execute(
            select(func.count())
            .select_from(
                db.items.outerjoin(quality_db.scans, quality_db.scans.c.id == db.items.c.scan_id)
            )
            .where(
                db.items.c.batch_id == batch_id,
                db.items.c.status == "accepted",
                or_(quality_db.scans.c.id.is_(None), quality_db.scans.c.status != "succeeded"),
            )
        ).scalar_one()
        if invalid:
            raise CleanedBatchError("INVALID_CLEANED_BATCH", "accepted item has no successful scan")
        return batch

    @staticmethod
    def _accepted_query(batch_id: str) -> Any:
        """保留 accepted 的左连接行；引用损坏需报错，不能悄悄少返回一个成员。"""
        scans, records, streams = quality_db.scans, catalog_db.recordings, catalog_db.streams
        bindings, revisions = catalog_db.source_revision_assets, catalog_db.source_revisions
        return (
            select(
                db.items,
                scans.c.source_revision_id,
                scans.c.recording_id,
                scans.c.stream_id,
                scans.c.operator_version,
                scans.c.config_sha256.label("scan_config_sha256"),
                records.c.primary_video_asset_id,
                records.c.duration_us,
                records.c.source_revision_id.label("recording_revision"),
                streams.c.asset_id.label("stream_asset"),
                streams.c.modality,
                streams.c.recording_id.label("stream_recording"),
                revisions.c.status.label("source_status"),
                bindings.c.asset_snapshot_json.label("video_snapshot"),
            )
            .select_from(
                db.items.outerjoin(scans, scans.c.id == db.items.c.scan_id)
                .outerjoin(records, records.c.id == scans.c.recording_id)
                .outerjoin(streams, streams.c.id == scans.c.stream_id)
                .outerjoin(revisions, revisions.c.id == scans.c.source_revision_id)
                .outerjoin(
                    bindings,
                    (bindings.c.source_revision_id == scans.c.source_revision_id)
                    & (bindings.c.asset_id == records.c.primary_video_asset_id),
                )
            )
            .where(db.items.c.batch_id == batch_id, db.items.c.status == "accepted")
        )

    @staticmethod
    def _accepted_refs(
        connection: Connection, rows: list[RowMapping]
    ) -> tuple[CleanedVideoRef, ...]:
        if not rows:
            return ()
        companions: dict[str, dict[str, Asset]] = defaultdict(dict)
        bindings, streams = catalog_db.source_revision_assets, catalog_db.streams
        related = connection.execute(
            select(streams.c.recording_id, bindings.c.asset_snapshot_json)
            .join(
                bindings,
                (bindings.c.source_revision_id == streams.c.source_revision_id)
                & (bindings.c.asset_id == streams.c.asset_id),
            )
            .where(
                streams.c.recording_id.in_([r["recording_id"] for r in rows]),
                streams.c.modality != "rgb",
            )
            .order_by(bindings.c.asset_position)
        ).all()
        try:
            for recording_id, snapshot in related:
                asset = Asset.model_validate(snapshot)
                companions[str(recording_id)][str(asset.id)] = asset
            result = []
            for row in rows:
                asset = Asset.model_validate(row["video_snapshot"])
                if (
                    str(asset.id) != row["primary_video_asset_id"]
                    or asset.sha256 != row["sha256"]
                    or asset.uri != Path(row["path"]).as_uri()
                    or row["modality"] != "rgb"
                    or row["stream_asset"] != str(asset.id)
                    or row["stream_recording"] != row["recording_id"]
                    or row["recording_revision"] != row["source_revision_id"]
                    or row["source_status"] != "published"
                ):
                    raise ValueError("video identity or source scope mismatch")
                result.append(
                    CleanedVideoRef(
                        batch_id=row["batch_id"],
                        item_id=row["id"],
                        position=row["position"],
                        relative_path=row["relative_path"],
                        scan_id=row["scan_id"],
                        source_revision_id=row["source_revision_id"],
                        recording_id=row["recording_id"],
                        video_stream_id=row["stream_id"],
                        video_asset=asset,
                        companion_assets=tuple(companions[row["recording_id"]].values()),
                        duration_us=row["duration_us"],
                        operator_version=row["operator_version"],
                        scan_config_sha256=row["scan_config_sha256"],
                    )
                )
            return tuple(result)
        except (ValueError, TypeError) as exc:
            raise CleanedBatchError("INVALID_CLEANED_BATCH", str(exc)) from exc

    def accepted_page(
        self, batch_id: str, *, after_position: int = -1, limit: int = 100
    ) -> CleanedVideoPage:
        if (
            type(after_position) is not int
            or after_position < -1
            or type(limit) is not int
            or not 1 <= limit <= 1000
        ):
            raise ValueError("invalid cursor or page limit")
        with self.engine.connect() as connection:
            batch = self._ready_batch(connection, batch_id)
            rows = list(
                connection.execute(
                    self._accepted_query(batch_id)
                    .where(db.items.c.position > after_position)
                    .order_by(db.items.c.position)
                    .limit(limit + 1)
                ).mappings()
            )
            total: int = connection.execute(
                select(func.count())
                .select_from(db.items)
                .where(db.items.c.batch_id == batch_id, db.items.c.status == "accepted")
            ).scalar_one()
            return CleanedVideoPage(
                batch_id=UUID(batch_id),
                policy_version=batch["policy_version"],
                config_sha256=batch["config_sha256"],
                total=total,
                items=self._accepted_refs(connection, rows[:limit]),
                next_after_position=rows[limit - 1]["position"] if len(rows) > limit else None,
            )

    def accepted_item(self, batch_id: str, item_id: str) -> CleanedVideoRef:
        with self.engine.connect() as connection:
            self._ready_batch(connection, batch_id)
            row = (
                connection.execute(self._accepted_query(batch_id).where(db.items.c.id == item_id))
                .mappings()
                .first()
            )
            if row is None:
                raise CleanedBatchError("MEMBER_NOT_FOUND", "item is not accepted in this batch")
            return self._accepted_refs(connection, [row])[0]

    def page(
        self,
        batch_id: str,
        *,
        status: str = "all",
        reason: str = "",
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        # all 用于监控；下游取有效数据时需显式筛选 accepted。
        # 状态与原因过滤在 SQL 中完成，然后分页，不把整个批次加载到界面内存。
        if status not in {"all", "pending", "running", "accepted", "rejected", "error"}:
            raise ValueError("invalid status")
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid page bounds")
        conditions = [db.items.c.batch_id == batch_id]
        if status != "all":
            conditions.append(db.items.c.status == status)
        if reason:
            conditions.append(
                db.items.c.id.in_(select(db.reasons.c.item_id).where(db.reasons.c.code == reason))
            )
        with self.engine.connect() as connection:
            total = connection.execute(
                select(func.count()).select_from(db.items).where(*conditions)
            ).scalar_one()
            rows = [
                dict(row)
                for row in connection.execute(
                    select(db.items)
                    .where(*conditions)
                    .order_by(db.items.c.position)
                    .limit(limit)
                    .offset(offset)
                ).mappings()
            ]
            self._attach_reasons(connection, rows)
            return {"total": total, "items": rows}

    @staticmethod
    def _attach_reasons(connection: Any, rows: list[dict[str, Any]]) -> None:
        # 一次取回本页所有原因，避免每条视频都单独执行一次标签查询。
        tags: dict[str, list[str]] = defaultdict(list)
        if rows:
            for item_id, code in connection.execute(
                select(db.reasons)
                .where(db.reasons.c.item_id.in_([row["id"] for row in rows]))
                .order_by(db.reasons.c.code)
            ):
                tags[item_id].append(code)
        for row in rows:
            row["reasons"] = tags[row["id"]]

    def detail(self, item_id: str) -> dict[str, Any]:
        # 详情按 scan_id 关联检测证据，不重新扫描视频；区间最多展示前 100 条。
        # 重复项可能没有自己的 scan_id，界面会显示 keeper_id 指向的保留代表。
        with self.engine.connect() as connection:
            row = (
                connection.execute(select(db.items).where(db.items.c.id == item_id))
                .mappings()
                .first()
            )
            if row is None:
                raise KeyError(item_id)
            result = dict(row)
            self._attach_reasons(connection, [result])
            if result["scan_id"]:
                result["metrics"] = [
                    dict(r)
                    for r in connection.execute(
                        select(quality_db.metrics).where(
                            quality_db.metrics.c.scan_id == result["scan_id"]
                        )
                    ).mappings()
                ]
                result["findings"] = [
                    dict(r)
                    for r in connection.execute(
                        select(quality_db.findings)
                        .where(quality_db.findings.c.scan_id == result["scan_id"])
                        .order_by(quality_db.findings.c.start_frame)
                        .limit(100)
                    ).mappings()
                ]
            return result
