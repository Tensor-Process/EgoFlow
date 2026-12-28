"""Re-plan against pinned inputs, stage verified files, then commit a single receipt."""

import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO, Protocol
from uuid import UUID, uuid4

from egoflow.application.annotations.archive import build
from egoflow.application.exports.planning import RULES, Plan, Registry, plan_target
from egoflow.connectors.errors import optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.annotations.exporting import (
    VERSION,
    Basis,
    Delivery,
    ExportSpec,
    TrainingPlan,
    plan_export,
)
from egoflow.datasets.annotations.splitting import ActionFilter
from egoflow.datasets.exports.contracts import Command, CommandV2, ReceiptV2, Result, SpecV2
from egoflow.datasets.frame_clock import Clock, frame_clock
from egoflow.datasets.preview_contracts import GalleryError


class Store(Protocol):
    def basis(self, dataset: str, rid: str, spec: ExportSpec) -> Basis: ...
    def prior(self, dataset: str, rid: str, cmd: Command) -> Result | None: ...
    def save(self, dataset: str, cmd: Command, result: Result) -> Result: ...


def preview(store: Store, dataset: str, rid: str, spec: ExportSpec) -> tuple[Basis, TrainingPlan]:
    basis = store.basis(dataset, rid, spec)
    optional_module("numpy", "video")
    if spec.media == "mp4" and "libx264" not in optional_module("av", "video").codecs_available:
        raise ValueError("当前环境缺少 MP4 编码器，请安装支持 libx264 的 PyAV")
    rules = ActionFilter.create(basis.action_selection(spec), spec.query)
    whole = spec.unit == "episode" and not spec.filters_actions
    times: dict[str, Clock] = {}
    for m in basis.selected:
        if not whole and not rules.needs_clock(m.source):
            continue
        if m.source.stream not in times:
            times[m.source.stream] = frame_clock(m.media.video, m.media.count, m.media.track)
    plan = plan_export(basis, spec, times)
    verified: set[str] = set()
    for row in plan.rows:
        media = row.member.media
        if spec.hands and row.member.source.hand and not media.hands:
            raise ValueError("所选快照的手部标注资产缺失")
        for asset in (
            media.hands if spec.hands else None,
            media.auxiliary if spec.sensors else None,
        ):
            if asset and str(asset.id) not in verified:
                if asset.media_type == "application/x-hdf5":
                    optional_module("h5py", "trajectory")
                with verified_open(asset, reuse=True):
                    verified.add(str(asset.id))
    return basis, plan


def open_delivery(root: Path, result: Result) -> BinaryIO:
    try:
        handle = (root / f"{UUID(result.id)}.zip").open("rb")
    except OSError as exc:
        raise GalleryError("EXPORT_NOT_FOUND", "导出文件已不可用，请重新导出") from exc
    try:
        if hashlib.file_digest(handle, "sha256").hexdigest() != result.sha256:
            raise GalleryError("EXPORT_CHANGED", "导出文件校验不一致，请重新导出")
        handle.seek(0)
        return handle
    except BaseException:
        handle.close()
        raise


def preview_target(store: Store, dataset: str, rid: str, spec: SpecV2, registry: Registry) -> Plan:
    adapter = registry.resolve(spec)
    source = spec.source_spec(standalone=adapter.standalone)
    basis, plan = preview(store, dataset, rid, source)
    return plan_target(adapter, basis, plan, spec)


def export(
    store: Store, root: Path, dataset: str, rid: str, cmd: Command, registry: Registry | None = None
) -> Result:
    if previous := store.prior(dataset, rid, cmd):
        return previous
    target = None
    if isinstance(cmd, CommandV2):
        if registry is None:
            raise ValueError("缺少导出格式注册表")
        target = preview_target(store, dataset, rid, cmd.spec, registry)
        basis, plan = target.basis, target.dataset
    else:
        basis, plan = preview(store, dataset, rid, cmd.spec)
    report = plan.estimate
    if cmd.plan_id != report.plan_id:
        raise GalleryError("PLAN_CHANGED", "训练导出预估已变化，请重新确认")
    if report.blocked:
        raise ValueError(report.blocked)
    if basis.parent and not cmd.confirm_parent:
        raise ValueError("请确认使用父任务的完整时段和原始标注")
    root.mkdir(parents=True, exist_ok=True)
    identifier = str(uuid4())
    final = root / f"{identifier}.zip"
    with TemporaryDirectory(dir=root) as temporary:
        path = Path(temporary) / "export.zip"
        if isinstance(cmd, CommandV2):
            assert registry is not None and target is not None
            registry.resolve(cmd.spec).write(target, path)
        else:
            build(path, basis, plan, cmd.spec)
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
            os.fsync(handle.fileno())
        fields = dict(
            id=identifier,
            release_id=rid,
            source_release_id=basis.source_release_id,
            snapshot_id=basis.snapshot_id,
            manifest_sha256=basis.manifest_sha256,
            plan_id=report.plan_id,
            created_at=datetime.now(UTC).isoformat(),
            records=report.records,
            frames=report.frames,
            duration_us=report.duration_us,
            sha256=digest,
            size_bytes=path.stat().st_size,
        )
        result: Result
        if isinstance(cmd, CommandV2):
            assert target is not None
            result = ReceiptV2.model_validate(
                fields
                | dict(
                    spec=cmd.spec,
                    version=cmd.spec.target.version,
                    implementation=target.implementation,
                    rules_version=RULES,
                    resolved=target.report.resolved,
                )
            )
        else:
            result = Delivery.model_validate(fields | dict(spec=cmd.spec, version=VERSION))
        os.link(path, final)
        committed = False
        try:
            saved = store.save(dataset, cmd, result)
            committed = saved.id == identifier
            return saved
        finally:
            if not committed:
                final.unlink(missing_ok=True)
