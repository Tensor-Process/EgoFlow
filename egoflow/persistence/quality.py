"""短事务保存有界标量批次，完成扫描后原子发布汇总；像素不入库。"""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.operators.quality import VERSION, CheckResult, Finding, MetricSample, QualityConfig
from egoflow.persistence import quality_v1 as db
from egoflow.persistence.sqlite import metadata_engine, require_current_schema


class QualityRepository:
    """只持久化标量和区间；所有写操作使用短事务，不把解码放进事务。

    running/failed 的逐帧记录可用于进度与诊断；正式筛选应限定 succeeded。
    终态和追加写约束由 quality_v1 的数据库触发器进一步保护。
    """

    def __init__(self, settings: LocalStorageConfig):
        # 不隐式初始化/升级，避免一次查询或分析调用意外改变数据库版本。
        self.engine = metadata_engine(settings)
        with self.engine.connect() as connection:
            require_current_schema(connection)

    def close(self) -> None:
        self.engine.dispose()

    def start(self, revision: str, recording: str, stream: str, config: QualityConfig) -> str:
        """固定输入引用和配置，为一次独立扫描分配身份；重跑不覆盖旧 scan。"""
        from egoflow.core.contracts import content_digest

        scan_id = str(uuid4())
        with self.engine.begin() as connection:
            connection.execute(
                db.scans.insert().values(
                    id=scan_id,
                    source_revision_id=revision,
                    recording_id=recording,
                    stream_id=stream,
                    operator_version=VERSION,
                    # 配置摘要使用规范 JSON，而非文件路径或字典 repr，方便复现比较。
                    config_sha256=content_digest(config.model_dump(mode="json")),
                    config_json=config.model_dump(mode="json"),
                    status="running",
                    created_at=datetime.now(UTC).isoformat(),
                    processed_frames=0,
                )
            )
        return scan_id

    def append(self, scan_id: str, samples: list[MetricSample], findings: list[Finding]) -> None:
        """原子追加当前批次；传入顺序应为完整扫描的递增帧号。"""
        if not samples and not findings:
            return
        # 样本、进度和已结束区间一起提交，任一插入失败会整体回滚。
        with self.engine.begin() as connection:
            if samples:
                connection.execute(
                    db.samples.insert(),
                    [{"scan_id": scan_id, **asdict(frame_metrics)} for frame_metrics in samples],
                )
                connection.execute(
                    db.scans.update()
                    .where(db.scans.c.id == scan_id)
                    .values(
                        # 帧号从 0 开始且本服务全量扫描，因此末帧号 + 1 即已处理数。
                        # 若将来支持抽样/区间任务，不能直接沿用这一进度定义。
                        processed_frames=samples[-1].frame_index + 1,
                    )
                )
            if findings:
                connection.execute(
                    db.findings.insert(),
                    [
                        {"id": str(uuid4()), "scan_id": scan_id, **asdict(finding)}
                        for finding in findings
                    ],
                )

    def finish(self, scan_id: str, checks: list[CheckResult]) -> None:
        """汇总结论与成功状态原子发布；失败回滚后不会留下半套正式汇总。"""
        with self.engine.begin() as connection:
            for check in checks:
                connection.execute(
                    db.checks.insert().values(
                        scan_id=scan_id,
                        operator=check.operator,
                        status=check.status,
                        reason=check.reason,
                    )
                )
                if check.metrics:
                    connection.execute(
                        db.metrics.insert(),
                        [
                            {
                                "scan_id": scan_id,
                                "operator": check.operator,
                                "metric": key,
                                "value": value,
                            }
                            for key, value in check.metrics.items()
                        ],
                    )
            # 先插结果，最后转换终态：转换后触发器禁止继续追加结果。
            # succeeded 表示执行完成，不要求每个 check 都是 pass。
            connection.execute(
                db.scans.update()
                .where(db.scans.c.id == scan_id)
                .values(
                    status="succeeded",
                    finished_at=datetime.now(UTC).isoformat(),
                )
            )

    def fail(self, scan_id: str, code: str, message: str) -> None:
        """保存执行错误并封存扫描；保留已有临时采样，不生成质量通过结论。"""
        with self.engine.begin() as connection:
            connection.execute(
                db.scans.update()
                .where(db.scans.c.id == scan_id)
                .values(
                    status="failed",
                    error_code=code,
                    error_message=message,
                    finished_at=datetime.now(UTC).isoformat(),
                )
            )

    def list_scans(self, *, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid page bounds")
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    select(db.scans)
                    .order_by(db.scans.c.created_at.desc())
                    .offset(offset)
                    .limit(limit)
                ).mappings()
            ]

    def get(self, scan_id: str) -> dict[str, Any]:
        """查询体只含摘要，逐帧数据由 samples_page 分页读取。

        诊断查询有意允许 running/failed；调用方必须结合 status 解释结果，
        不能仅凭已存在部分 samples 就认为整条视频检查完成。
        """
        with self.engine.connect() as connection:
            row = (
                connection.execute(select(db.scans).where(db.scans.c.id == scan_id))
                .mappings()
                .one_or_none()
            )
            if row is None:
                raise KeyError(scan_id)
            result = dict(row)
            result["checks"] = [
                dict(item)
                for item in connection.execute(
                    select(db.checks).where(db.checks.c.scan_id == scan_id)
                ).mappings()
            ]
            result["metrics"] = [
                dict(item)
                for item in connection.execute(
                    select(db.metrics).where(db.metrics.c.scan_id == scan_id)
                ).mappings()
            ]
            return result

    def samples_page(
        self, scan_id: str, *, after_frame: int = -1, limit: int = 100
    ) -> list[dict[str, Any]]:
        # 帧号游标分页：下一页传入上一页末帧号，避免一次载入长视频全部指标。
        if not 1 <= limit <= 1000 or after_frame < -1:
            raise ValueError("invalid page bounds")
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    select(db.samples)
                    .where(db.samples.c.scan_id == scan_id, db.samples.c.frame_index > after_frame)
                    .order_by(db.samples.c.frame_index)
                    .limit(limit)
                ).mappings()
            ]

    def timeline_evidence(self, source_revision_id: str, stream_id: str) -> list[dict[str, Any]]:
        """Read complete frame evidence from the latest succeeded scan for this input."""
        with self.engine.connect() as connection:
            scan = connection.execute(
                select(db.scans.c.id, db.scans.c.processed_frames)
                .where(
                    db.scans.c.source_revision_id == source_revision_id,
                    db.scans.c.stream_id == stream_id,
                    db.scans.c.status == "succeeded",
                )
                .order_by(db.scans.c.created_at.desc())
                .limit(1)
            ).one_or_none()
            if scan is None:
                return []
            frames = (
                connection.execute(
                    select(
                        db.samples.c.frame_index,
                        db.samples.c.time_us,
                        db.samples.c.corrupt,
                        db.samples.c.black,
                        db.samples.c.blurry,
                    )
                    .where(db.samples.c.scan_id == scan.id)
                    .order_by(db.samples.c.frame_index)
                )
                .mappings()
                .all()
            )
        return [dict(frame) for frame in frames] if len(frames) == scan.processed_frames else []

    def findings_page(
        self, scan_id: str, *, offset: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        if not 1 <= limit <= 1000 or offset < 0:
            raise ValueError("invalid page bounds")
        # 相同起始帧可能同时有多个原因，用 id 作为次排序键保持稳定顺序。
        with self.engine.connect() as connection:
            return [
                dict(row)
                for row in connection.execute(
                    select(db.findings)
                    .where(db.findings.c.scan_id == scan_id)
                    .order_by(db.findings.c.start_frame, db.findings.c.id)
                    .offset(offset)
                    .limit(limit)
                ).mappings()
            ]
