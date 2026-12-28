"""本地同步质检应用服务：固定来源 → 统一读取 → 增量算子 → 短事务 SQL。"""

from collections.abc import Callable
from contextlib import closing
from typing import Any
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from egoflow.connectors.reading import iter_batches
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.catalog import SourceCatalog
from egoflow.datasets.reading import DecodedVideoBatch, Selection
from egoflow.operators.quality import (
    CheckResult,
    Finding,
    MetricSample,
    QualityConfig,
    VideoQuality,
)
from egoflow.persistence.quality import QualityRepository


class VideoQualityService:
    """无任务队列/租约；一条 scan 对应一个 Recording 的完整 RGB 流。"""

    def __init__(self, settings: LocalStorageConfig):
        self.catalog = SourceCatalog(settings)
        self.results = QualityRepository(settings)

    def close(self) -> None:
        self.catalog.close()
        self.results.close()

    def scan(
        self,
        revision_id: UUID | str,
        recording_id: UUID | str,
        config: QualityConfig | None = None,
        *,
        on_started: Callable[[str], None] | None = None,
        stream_id: UUID | str | None = None,
    ) -> dict[str, Any]:
        """扫描一条已发布视频并返回 SQL 摘要；不会重新导入或修改原始文件。

        调用链：固定来源 → RGB Selection → 有界读取 → 增量计算 → 批量入库。
        返回的 status 是执行状态，各项质量判定另存于 checks。
        输入归属错误在创建 scan 前抛出；执行期间的常规错误保存为 failed 扫描。
        """
        config = config or QualityConfig()
        # 读取指定的不可变来源版本，不能在扫描中途改用“最新来源”。
        # get() 读回目录元信息；视频内容身份在后面的读取器中再次校验。
        manifest = self.catalog.get(revision_id).manifest
        recording = next((r for r in manifest.recordings if str(r.id) == str(recording_id)), None)
        if recording is None:
            raise ValueError("recording does not belong to source revision")
        streams = [
            s
            for s in manifest.streams
            if s.recording_id == recording.id
            and s.modality == "rgb"
            and (stream_id is None or str(s.id) == str(stream_id))
        ]
        if len(streams) != 1:
            raise ValueError("exactly one RGB stream required")
        stream = streams[0]
        # 一帧一批，最多 64 MiB 像素；这个预算不包括解码器/NumPy 工作区。
        selection = Selection(
            source_revision_id=manifest.id,  # 使用哪个已固定的来源版本
            recording_id=recording.id,  # 使用来源里的哪条视频
            stream_id=stream.id,  # 使用视频里的哪条流，例如 RGB 视频流
            max_samples=1,  # 每批最多返回 1 帧
            max_bytes=64 * 1024 * 1024,  # 每批像素数据最多 64 MiB
        )
        # start() 只做短事务登记；整个解码循环不占用 SQLite 写事务。
        # 每次重跑都会产生新 scan_id，旧扫描结果不会被覆盖。
        scan_id = self.results.start(str(manifest.id), str(recording.id), str(stream.id), config)
        # 这里累积的是标量和区间，不是帧像素。128 帧只是落库批量大小，
        # 与上面 Selection 中“一帧一批”的解码输出预算是两回事。
        frame_metrics_batch: list[MetricSample] = []
        findings: list[Finding] = []
        try:
            if on_started is not None:
                # 批量清洗在此把 scan_id 连到 cleaning_items；必须早于耗时解码，
                # 才能在进程中断后定位到遗留扫描。单视频 CLI 不需要传此回调。
                on_started(scan_id)
            # 每条视频独享算子实例，上一帧 PTS 和连续区间状态不能与其他视频共享。
            operator = VideoQuality(config, stream.time.time_base)
            # 整条视频仅创建这一个读取迭代器。closing 保证计算/写库异常时，
            # 提前关闭生成器，从而释放读取器持有的文件与解码器资源。
            with closing(iter_batches(manifest, selection)) as batches:
                for batch in batches:
                    if not isinstance(batch, DecodedVideoBatch):
                        raise TypeError("expected decoded video batch")
                    for frame in batch.frames:
                        # consume 内共享当前帧的灰度图，依次计算所有基础指标。
                        # 返回当前帧的单帧异常和刚结束的连续异常区间。
                        frame_metrics, anomaly_frame_ranges = operator.consume(frame)
                        frame_metrics_batch.append(frame_metrics)
                        findings.extend(anomaly_frame_ranges)
                        if len(frame_metrics_batch) >= 128:
                            # 成功提交后才清空缓冲；这些记录在扫描完成前只是临时证据。
                            self.results.append(scan_id, frame_metrics_batch, findings)
                            frame_metrics_batch.clear()
                            findings.clear()
            # 读取迭代器正常耗尽后，verified_open 的末尾身份校验也已完成。
            # finish 同时收尾延续到视频末尾的异常区间，并生成整段扫描的汇总。
            # 不能放进 finally：异常中断的视频不具备完整覆盖证据。
            checks, anomaly_frame_ranges = operator.finish()
            findings.extend(anomaly_frame_ranges)
            self.results.append(scan_id, frame_metrics_batch, findings)
            frame_metrics_batch.clear()
            findings.clear()
            # 哈希重复无需再次解码；比较范围固定为此来源版本的全部 Recording。
            # 比较发布时登记的文件字节身份，不代表重编码后的近重复检测。
            assets = {asset.id: asset for asset in manifest.assets}
            digest = assets[recording.primary_video_asset_id].sha256
            matches = sum(
                r.id != recording.id and assets[r.primary_video_asset_id].sha256 == digest
                for r in manifest.recordings
            )
            checks.append(
                CheckResult(
                    "hash_duplicate",
                    "fail" if matches else "pass",
                    None,
                    {"matching_recordings_in_source_revision": matches},
                )
            )
            # 发布汇总与标记 succeeded 在同一事务中完成。
            # 即使某个 check 是 fail（例如检测到黑屏），本次执行仍可 succeeded。
            self.results.finish(scan_id, checks)
        except (Exception, KeyboardInterrupt) as error:
            # 已交付帧保留为临时证据，不能生成全范围通过结论。
            # 解码/计算中断时，尽量保存尚未提交的标量；SQL 自身报错时不在这里
            # 盲目重试同一批插入。后续记录失败状态也依赖数据库仍可写，无法保证成功。
            if not isinstance(error, SQLAlchemyError):
                self.results.append(scan_id, frame_metrics_batch, findings)
            code = getattr(
                error,
                "code",
                "INTERRUPTED" if isinstance(error, KeyboardInterrupt) else type(error).__name__,
            )
            self.results.fail(scan_id, str(code), str(error))
            # 保存诊断后继续向上传播用户中断，保留 Ctrl-C 语义。
            if isinstance(error, KeyboardInterrupt):
                raise
        return self.results.get(scan_id)
