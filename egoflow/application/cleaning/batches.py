"""批量机器清洗：固定输入清单、逐文件隔离、有限重试、文件级恢复和 SQL 查询。"""

import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from egoflow.application.cleaning.coordination import launch_lock, worker_lock
from egoflow.application.quality import VideoQualityService
from egoflow.connectors.contracts import EgoDexSpec, PublishedSourceRevision, RawVideoSpec
from egoflow.connectors.sources.local import inspect_source, validate_source
from egoflow.connectors.storage.local import inspect_asset
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.operators.cleaning import (
    POLICY_VERSION,
    CleaningConfig,
    CleaningDecision,
    CleaningItem,
    rejection_reasons,
)
from egoflow.persistence.cleaning import CleaningRepository


class _ScanExecutionError(Exception):
    """把扫描的 failed 响应接入统一重试路径，并保留可为空的原始错误消息。"""

    def __init__(self, message: str | None):
        super().__init__(message)
        self.message = message


class CleaningService:
    """界面和 CLI 共用 create/run/batches/page/detail；只有 run 会读取视频内容。"""

    # 主链路：run 取任务 → _process 重试/提交 → _process_once 执行 → 返回 CleaningDecision。
    # batch/page/detail 是查询侧，供 CLI 和网页展示同一份已保存的结果。
    def __init__(self, settings: LocalStorageConfig):
        self.settings = settings
        self.repository = CleaningRepository(settings)
        # 保留既有诊断/测试入口；实际 SQL 与引擎生命周期均归 repository 管理。
        self.engine = self.repository.engine

    def close(self) -> None:
        self.repository.close()

    def create(self, root: Path, config: CleaningConfig | None = None) -> str:
        # 此处固定的是路径清单及策略；文件内容的 SHA-256 在实际处理时计算。
        # 后来新增的文件不会自动进入本批，已有文件在处理期间变化则另记原因。
        config = config or CleaningConfig()
        root = root.resolve(strict=True)
        candidates = (
            [root]
            if root.is_file()
            else sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() == ".mp4")
        )
        if not candidates or any(p.suffix.lower() != ".mp4" for p in candidates):
            raise ValueError("no MP4 videos found")
        base = root if root.is_dir() else root.parent
        paths = []
        for path in candidates:
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(base):
                raise ValueError("video symlink points outside the selected directory")
            paths.append(resolved)
        # 先解析真实路径再去重、排序；position 同时决定处理顺序与重复组的优先级。
        paths = sorted(set(paths))
        return self.repository.create(root, base, paths, config)

    def run(self, batch_id: str, *, max_items: int | None = None) -> dict[str, Any]:
        """重启从未完成的视频继续；已终态的视频不重扫，不承诺帧内恢复。"""
        # 锁覆盖恢复、选取成员和整个执行循环，而不是只保护一次 SQL 领取。
        # 因此当前实现是同一数据库单执行器，不能直接当作多 Worker 调度器使用。
        batch = self.batch(batch_id)
        if batch["status"] == "completed":
            return batch
        with ExitStack() as execution:
            with launch_lock(self.settings):
                execution.enter_context(worker_lock(self.settings))
                if self.repository.requires_task_controls(batch_id):
                    raise RuntimeError(
                        "version cleaning tasks must use task controls; cleaning slot is reserved"
                    )
            return self._run(batch_id, max_items=max_items)

    def _run(self, batch_id: str, *, max_items: int | None) -> dict[str, Any]:
        batch = self.batch(batch_id)
        if batch["status"] == "completed":
            return batch
        config = CleaningConfig.model_validate(batch["config_json"])
        if batch["policy_version"] != POLICY_VERSION:
            raise ValueError("policy version differs; create a new batch")
        quality = VideoQualityService(self.settings)
        processed = 0
        try:
            self.repository.start_batch(batch_id)
            while max_items is None or processed < max_items:
                item = self.repository.next_pending(batch_id)
                if item is None:
                    break
                self.repository.mark_running(item.id)
                self._process(item, quality, config)
                processed += 1
            self.repository.complete_batch(batch_id)
        except BaseException:
            self.repository.interrupt_batch(batch_id)
            raise
        finally:
            quality.close()
        return self.batch(batch_id)

    def _process(
        self, item: CleaningItem, quality: VideoQualityService, config: CleaningConfig
    ) -> None:
        """负责重试与最终提交；正常决定来自 _process_once，不在这里展开扫描细节。"""
        started = time.monotonic()
        for attempt in range(config.max_attempts):
            # 保持原先的事务边界：尝试登记失败向上传播，避免在数据库不可写时盲目重试。
            self.repository.record_attempt(item.id)
            try:
                decision = self._process_once(item, quality, config)
                # 提交也属于本次尝试；提交失败时仍按原逻辑重试该文件。
                self.repository.finish(item.id, decision, started)
                return
            except (KeyboardInterrupt, SystemExit):
                raise
            except Exception as error:
                if attempt + 1 < config.max_attempts:
                    continue
                # scan 返回 failed 时保留它的原始错误文本；抛出异常时保留原类型前缀。
                message = (
                    error.message
                    if isinstance(error, _ScanExecutionError)
                    else f"{type(error).__name__}: {error}"
                )
                decision = CleaningDecision(
                    status="error", reasons=("EXECUTION_FAILED",), error_message=message
                )
                self.repository.finish(item.id, decision, started)

    def _process_once(
        self,
        item: CleaningItem,
        quality_service: VideoQualityService,
        cleaning_config: CleaningConfig,
    ) -> CleaningDecision:
        """执行一次身份核对、去重、接入和扫描，返回通过/排除决定；执行失败抛异常。

        哈希和 scan_id 是恢复证据，仍在处理中及时保存；仅最终决定交给外层提交。

        Args:
            item: 当前批次中的单个视频任务，包含文件路径、来源类型及已记录的哈希。
                首次核验成功后会更新其 sha256，供后续重试检查文件是否变化。
            quality_service: 视频质检服务，用于发布来源并扫描视频。
            cleaning_config: 本批次固定的质检参数和自动清洗规则。

        Returns:
            本次处理的清洗决定。合格返回 accepted，不合格返回 rejected；
            决定中包含排除原因，重复文件还包含保留成员的 ID。执行异常向外抛出，
            由调用方重试并在重试耗尽后记录 error。
        """
        inspected_video_asset = inspect_asset(item.path, "video/mp4", datetime.now(UTC))
        if item.sha256 and item.sha256 != inspected_video_asset.sha256:
            return CleaningDecision(status="rejected", reasons=("INPUT_CHANGED",))
        self.repository.record_identity(item.id, inspected_video_asset.sha256)
        # 跨本次调用的多次尝试保留期望身份，不能让重试悄悄追随文件新内容。
        item.sha256 = inspected_video_asset.sha256
        keeper_id = self.repository.find_keeper(item.batch_id, inspected_video_asset.sha256)  # 查重
        if keeper_id:
            return CleaningDecision(status="rejected", reasons=("DUPLICATE",), keeper_id=keeper_id)
        # 视频接入准备方法：根据 item.adapter 选择 EgoDex 或普通视频接入方式

        # 接入成功：返回 PublishedSourceRevision，里面的 manifest 包含视频、流和来源信息。
        # 接入不合格：返回 CleaningDecision，例如视频损坏时返回带 DECODE_INTEGRITY 原因的排除决定。
        # 运行环境出错：例如缺少依赖，抛出异常，由外层 _process 重试。
        source_result = self._prepare_source(item, quality_service)
        if isinstance(source_result, CleaningDecision):
            return source_result
        manifest = source_result.manifest
        recording = manifest.recordings[0]
        source_video_asset = next(
            asset for asset in manifest.assets if asset.id == recording.primary_video_asset_id
        )
        if source_video_asset.sha256 != inspected_video_asset.sha256:
            return CleaningDecision(status="rejected", reasons=("INPUT_CHANGED",))

        scan_result = quality_service.scan(
            manifest.id,
            recording.id,
            cleaning_config.quality,
            on_started=lambda scan_id: self.repository.link_scan(item.id, scan_id),
        )
        if scan_result["status"] != "succeeded":
            raise _ScanExecutionError(scan_result.get("error_message"))
        # 根据本次扫描 ID，从数据库查询并汇总视频中的异常区间。
        interval_summaries = self.repository.interval_summary(scan_result["id"])
        exclusion_reasons = tuple(
            rejection_reasons(scan_result, interval_summaries, cleaning_config)
        )
        return CleaningDecision(
            status="rejected" if exclusion_reasons else "accepted", reasons=exclusion_reasons
        )

    def _prepare_source(
        self, item: CleaningItem, quality: VideoQualityService
    ) -> PublishedSourceRevision | CleaningDecision:
        """成功时返回固定来源；接入不合格时返回排除决定；依赖/执行故障抛异常。"""
        spec = (
            EgoDexSpec(uri=item.path.as_uri(), adapter_version="0.1")
            if item.adapter == "egodex"
            else RawVideoSpec(uri=item.path.as_uri(), adapter_version="0.1")
        )
        draft = inspect_source(spec)
        issues = [issue for issue in draft.issues if issue.severity == "error"]
        if not issues:
            return quality.catalog.publish(validate_source(draft), actor="local:cleaning")
        codes = {issue.code for issue in issues}
        if "DEPENDENCY_MISSING" in codes:
            raise RuntimeError("; ".join(issue.message for issue in issues))
        reasons = []
        if codes & {"VIDEO_DECODE_FAILED", "CORRUPT_VIDEO", "EMPTY_VIDEO"}:
            reasons.append("DECODE_INTEGRITY")
        if "ASSET_CHANGED" in codes:
            reasons.append("INPUT_CHANGED")
        return CleaningDecision(
            status="rejected",
            reasons=tuple(reasons or ["IMPORT_FAILED"]),
            error_message="; ".join(f"{issue.code}: {issue.message}" for issue in issues),
        )

    def batch(self, batch_id: str) -> dict[str, Any]:
        return self.repository.batch(batch_id)

    def batches(self) -> list[dict[str, Any]]:
        return self.repository.batches()

    def page(
        self,
        batch_id: str,
        *,
        status: str = "all",
        reason: str = "",
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        return self.repository.page(
            batch_id, status=status, reason=reason, offset=offset, limit=limit
        )

    def detail(self, item_id: str) -> dict[str, Any]:
        return self.repository.detail(item_id)
