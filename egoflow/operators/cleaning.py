"""机器清洗策略：检查证据映射为整条视频的排除原因，不访问存储。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from egoflow.core.contracts import Contract
from egoflow.operators.quality import QualityConfig

# 批次会记录此版本与配置摘要；恢复执行时据此检查策略版本是否匹配。
POLICY_VERSION = "automatic_video_cleaning_v1"
# 数据库保存稳定原因码，界面从接口取得中文标签；展示文案不参与判定。
REASON_LABELS = {
    "BLACK": "持续黑屏",
    "BLURRY": "持续模糊",
    "DECODE_INTEGRITY": "视频损坏",
    "PTS_INVALID": "时间轴异常",
    "QUALITY_UNKNOWN": "质量无法判定",
    "DUPLICATE": "文件重复",
    "IMPORT_FAILED": "接入失败",
    "EXECUTION_FAILED": "执行失败",
    "INPUT_CHANGED": "文件内容变化",
}


@dataclass
class CleaningItem:
    """单文件执行输入；仅保留执行链路需要的字段，不携带数据库行的全部列。

    sha256 在首次核验成功后更新，供同一次调用的后续重试检测输入变化。
    id 是批次成员 ID；对应视频的 recording_id 和 scan_id 由接入、扫描阶段产生。
    """

    id: str
    batch_id: str
    path: Path
    adapter: str
    sha256: str | None


@dataclass(frozen=True)
class CleaningDecision:
    """一次处理产生的最终决定；由持久化模块统一写入终态及原因。

    keeper_id 解释重复项保留了哪个成员，error_message 保存接入或执行错误。
    实际文件、逐帧指标和扫描 ID 不塞进结果对象，它们有各自的持久化记录。
    """

    status: Literal["accepted", "rejected", "error"]
    reasons: tuple[str, ...] = ()
    keeper_id: str | None = None
    error_message: str | None = None


class CleaningConfig(Contract):
    # quality 决定单帧如何检测；min_bad_interval_us 决定异常持续多久才整条排除。
    # 2.0 是现有全分辨率算法的启动阈值，不是跨设备通用的清晰度标准。
    quality: QualityConfig = Field(default_factory=lambda: QualityConfig(sharpness_threshold=2.0))
    min_bad_interval_us: int = Field(default=500_000, strict=True, ge=0)
    # 当前实现限制每次 _process 调用的尝试次数；中断恢复后会重新取得这份额度。
    # cleaning_items.attempts 另行累计历史次数，并未用于限制跨恢复的总次数。
    max_attempts: int = Field(default=2, strict=True, ge=1, le=5)

    @model_validator(mode="after")
    def requires_threshold(self) -> Self:
        # 单视频扫描允许只测指标；自动清洗必须有阈值才能给出清晰度决定。
        if self.quality.sharpness_threshold is None:
            raise ValueError("automatic cleaning requires a sharpness threshold")
        return self


def rejection_reasons(
    scan: dict[str, Any], intervals: list[dict[str, Any]], config: CleaningConfig
) -> list[str]:
    """只有完整检查可通过；黑屏/模糊以连续时长判定，未知边界不能自动通过。

    intervals 是每种异常的最大可靠持续时间及未知时间区间数量，来自 SQL 聚合。
    hash_duplicate 的组内代表由批次执行器按稳定输入顺序选取。
    """
    # succeeded 只表示扫描完成；具体质量是否合格还要读取下面各项 checks。
    # 中断留下的部分指标不能作为整条视频通过的证据。
    if scan["status"] != "succeeded":
        return ["EXECUTION_FAILED"]
    reasons: set[str] = set()
    checks = {check["operator"]: check for check in scan["checks"]}
    # 完整性和 PTS 按检查结论直接排除；缺少结论与发现明确错误分别留原因。
    for name, reason in (("decode_integrity", "DECODE_INTEGRITY"), ("pts", "PTS_INVALID")):
        check = checks.get(name)
        if check is None or check["status"] == "indeterminate":
            reasons.add("QUALITY_UNKNOWN")
        elif check["status"] != "pass":
            reasons.add(reason)
    # 黑屏/清晰度的单项 fail 可能只来自一帧，不直接等同于整条排除。
    # 先确认检查可判定，再用连续异常区间应用时长门槛。
    for name in ("black", "sharpness"):
        if name not in checks or checks[name]["status"] == "indeterminate":
            reasons.add("QUALITY_UNKNOWN")
    for interval in intervals:
        if interval["reason"] not in ("BLACK", "BLURRY"):
            continue
        if interval["unknown_count"]:
            # 没有可靠时间边界就无法证明异常短于门槛，也不能用平均 FPS 补时间。
            reasons.add("QUALITY_UNKNOWN")
        if interval["max_duration_us"] is not None and (
            interval["max_duration_us"] >= config.min_bad_interval_us
        ):
            reasons.add(interval["reason"])
    # 同一视频可同时命中多个原因；去重并排序，使落库与前端标签顺序稳定。
    # 空列表交给批次执行器解释为 accepted，非空列表解释为 rejected。
    return sorted(reasons)
