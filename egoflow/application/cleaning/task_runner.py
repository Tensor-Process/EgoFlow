"""Execute and publish a saved dataset-version cleaning task."""

import json
import os
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

from egoflow.application.cleaning.coordination import launch_lock, worker_lock
from egoflow.application.quality import VideoQualityService
from egoflow.connectors.storage.local import inspect_asset
from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.cleaning_task_contracts import CleaningTaskError
from egoflow.datasets.task_inputs import CleaningTaskInput
from egoflow.operators.cleaning import (
    POLICY_VERSION,
    CleaningConfig,
    CleaningDecision,
    rejection_reasons,
)
from egoflow.persistence.cleaning import CleaningRepository
from egoflow.persistence.cleaning_tasks import CleaningTaskRepository


class CleaningTaskRunner:
    def __init__(self, settings: LocalStorageConfig, repository: CleaningTaskRepository):
        self.settings = settings
        self.repository = repository

    def run(self, task: str, token: str) -> None:
        """在 Worker 进程中逐条处理任务输入，并在完成后发布输出版本。

        ``token`` 只由启动器发给本次 Worker。每次领取、更新和完成样本都会校验它，
        防止过期 Worker 写入当前运行代次。暂停和终止不会打断正在扫描的视频，而是
        在一个样本完成后停止领取下一条，故称为“样本边界”控制。
        """
        with ExitStack() as execution:
            # 锁从 Worker 启动一直持有到不再写数据库，保证每个数据库同时只运行
            # 一个清洗循环。
            execution.enter_context(worker_lock(self.settings))
            reason: str | None = None
            detail: str | None = None
            completed = False
            try:
                # 向数据库确认“这个 token 对应的 Worker 已真正开始运行”，也会把
                # 上次异常中断时遗留的 running 样本恢复为 pending。
                self.repository.acknowledge(task, token, os.getpid())
                t = self.repository.execution(task, token)
                config = CleaningConfig.model_validate(json.loads(t["config_json"]))
                if (
                    t["policy_version"] != POLICY_VERSION
                    or content_digest(config.model_dump(mode="json")) != t["config_sha256"]
                ):
                    raise ValueError("cleaning policy/configuration changed")
                quality = VideoQualityService(self.settings)
                decisions = CleaningRepository(self.settings)
                try:
                    while True:
                        # next_input 会原子地领取下一条 pending 样本；若用户请求
                        # 暂停/终止，它返回 None，Worker 因而在样本边界停下。
                        item = self.repository.next_input(task, token)
                        if item is None:
                            # 只有全部样本已有 accepted/rejected 决定时才会真正发布。
                            # 若刚收到暂停请求，publish 返回 False，下面会保存暂停状态。
                            completed = self.repository.publish(task, token)
                            break
                        self._process(task, token, item, quality, decisions, config)
                        # 单条样本重试耗尽后，整个版本清洗任务暂停，而不是跳过错误
                        # 样本继续发布一个不完整的新版本。
                        failure = self.repository.item_failure(item["cleaning_item_id"])
                        if failure is not None:
                            reason = "EXECUTION_FAILED"
                            detail = failure["error_message"]
                            break
                finally:
                    quality.close()
                    decisions.close()
            except (Exception, KeyboardInterrupt) as exc:
                reason = "WORKER_INTERRUPTED"
                detail = f"{type(exc).__name__}: {exc}"[:2000]
            if not completed:
                # Nonblocking coordination never waits for the execution lock.
                # Acquire launch coordination, release execution, THEN release SQL slot.
                while True:
                    try:
                        with launch_lock(self.settings):
                            # 先释放执行锁，再更新数据库任务状态。这样下一次恢复任务
                            # 能确认旧 Worker 已无法提交，而不会和它产生写入竞争。
                            execution.close()
                            self.repository.stop(task, token, reason=reason, detail=detail)
                        break
                    except RuntimeError:
                        time.sleep(0.03)

    def _process(
        self,
        task: str,
        token: str,
        item: CleaningTaskInput,
        quality: VideoQualityService,
        decisions: CleaningRepository,
        config: CleaningConfig,
    ) -> None:
        """处理一个样本：核对文件、扫描质量、作出决定，并记录最终状态。

        一个样本最多尝试 ``config.max_attempts`` 次。可预期的业务结果（文件变更、
        重复文件、质量不合格）会写成 rejected；只有扫描或运行本身持续失败才写成
        error，并由上层暂停整项任务。
        """
        started = time.monotonic()
        identifier = item["cleaning_item_id"]
        for attempt in range(config.max_attempts):
            self.repository.item_update(
                task, token, identifier, attempts=item["attempts"] + attempt + 1
            )
            try:
                # 每次执行都重新计算文件身份，避免任务提交后文件被替换却仍混入输出。
                asset = inspect_asset(Path(item["path"]), "video/mp4", datetime.now(UTC))
                if asset.sha256 != item["expected_video_sha256"]:
                    decision = CleaningDecision(status="rejected", reasons=("INPUT_CHANGED",))
                else:
                    # 相同字节内容只需保留批次中先通过的一个成员，后续成员不重复解码。
                    keeper = decisions.find_keeper(
                        self.repository.execution(task, token)["batch_id"], asset.sha256
                    )
                    if keeper:
                        decision = CleaningDecision(
                            status="rejected", reasons=("DUPLICATE",), keeper_id=keeper
                        )
                    else:
                        # 质量扫描会流式读取视频，并把逐帧指标和异常区间保存到 SQL。
                        # on_started 尽早保存 scan_id，方便意外中断后追踪这次扫描。
                        scan = quality.scan(
                            item["source_revision_id"],
                            item["recording_id"],
                            config.quality,
                            stream_id=item["video_stream_id"],
                            on_started=lambda scan_id: self.repository.item_update(
                                task, token, identifier, scan_id=scan_id
                            ),
                        )
                        if scan["status"] != "succeeded":
                            raise RuntimeError(
                                scan.get("error_message")
                                or scan.get("error_code")
                                or "quality scan failed"
                            )
                        # scan 成功只表示扫描完成；rejection_reasons 才根据完整证据
                        # 和本任务固定的阈值决定此视频能否进入输出版本。
                        reasons = tuple(
                            rejection_reasons(scan, decisions.interval_summary(scan["id"]), config)
                        )
                        decision = CleaningDecision(
                            status="rejected" if reasons else "accepted", reasons=reasons
                        )
                # 决定和耗时在同一处提交，之后该样本不再会被本次 Worker 领取。
                self.repository.finish_item(
                    task, token, identifier, decision, time.monotonic() - started
                )
                return
            except CleaningTaskError:
                raise
            except Exception as exc:
                if attempt + 1 == config.max_attempts:
                    self.repository.finish_item(
                        task,
                        token,
                        identifier,
                        CleaningDecision(
                            status="error",
                            reasons=("EXECUTION_FAILED",),
                            error_message=f"{type(exc).__name__}: {exc}"[:2000],
                        ),
                        time.monotonic() - started,
                    )
