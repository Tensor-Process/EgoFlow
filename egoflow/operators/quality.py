"""单次扫描的增量视频质检；只接收公共帧契约，不读取文件或访问 SQL。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from pydantic import Field

from egoflow.connectors.errors import optional_module
from egoflow.core.contracts import Contract, TimeBase
from egoflow.core.video import DecodedFrame

if TYPE_CHECKING:
    from numpy import float32
    from numpy.typing import NDArray

VERSION = "video_quality_v1"
Status = Literal["pass", "fail", "indeterminate"]


class QualityConfig(Contract):
    """灰度采用 RGB BT.601 加权，全分辨率 Laplacian 方差，阈值需按样本校准。"""

    # 单个像素的暗度阈值采用 [0,1]，计算时转换到灰度图的 [0,255]。
    black_pixel_threshold: float = Field(default=0.10, ge=0, le=1)
    # 一帧中暗像素达到此比例才判为黑帧；不是整段视频的黑屏占比阈值。
    black_ratio_threshold: float = Field(default=0.98, gt=0, le=1)
    # None 表示只计算原始清晰度，不给“是否模糊”的判定；不能把未知当作清楚。
    sharpness_threshold: float | None = Field(default=None, ge=0)
    # 原生相邻 PTS 的最大允许间隔（微秒），是显式策略，不是平均帧率推导。
    pts_gap_us: int = Field(default=500_000, gt=0, strict=True)


@dataclass(frozen=True)
class MetricSample:
    """一帧的标量结果；不含像素，适合分批入库和前端按帧查询。

    native_pts 是原生 tick；time_us 是 Recording 时间，未知保持 None。
    pts_delta_us 是有理数原生间隔转成浮点后的展示值；异常判断在转换前完成。
    dark_ratio 越高越暗，sharpness 是清晰度代理值；blurry=None 表示未能判定。
    """

    frame_index: int
    native_pts: int | None
    time_us: int | None
    duration_us: int | None
    corrupt: bool
    pts_delta_us: float | None
    dark_ratio: float
    sharpness: float | None
    black: bool
    blurry: bool | None


@dataclass(frozen=True)
class Finding:
    """可定位的异常：帧区间为 [start_frame,end_frame)，时间区间同为左闭右开。

    时间边界不可靠时两端均为 None，但始终保留帧号证据。
    """

    reason: str
    start_frame: int
    end_frame: int
    start_us: int | None
    end_us: int | None


@dataclass(frozen=True)
class CheckResult:
    """一次完整扫描的单项结论与汇总；status 属于质量判定而非执行状态。"""

    operator: str
    status: Status
    reason: str | None
    metrics: dict[str, float | int | None]


class VideoQuality:
    """每条视频一个实例；仅保留计数、上一帧时间及两个连续异常区间。"""

    def __init__(self, config: QualityConfig, time_base: TimeBase | None):
        """初始化一条视频的质检状态。

        Args:
            config: 本次扫描使用的黑帧、清晰度及 PTS 间隔阈值配置。
            time_base: 原生 PTS 每个 tick 对应的秒数，用于精确换算相邻帧间隔；
                None 表示时间基准未知，无法判断 PTS 间隔。
        """
        self.config = config
        self.time_base = time_base
        # 延迟加载可选计算依赖，导入配置/类型本身不要求已安装 NumPy。
        self.np = optional_module("numpy", "video")
        # 已处理的总帧数，也是黑帧占比的分母。
        self.count = 0
        # 读取器明确标记为损坏的帧数，不代表未成功解码的帧数。
        self.corrupt = 0
        # 达到黑帧判定阈值的帧数。
        self.black = 0
        # 清晰度低于已配置阈值的帧数；无法判定的帧不计入。
        self.blurry = 0
        # 原生 PTS 或时间基准缺失的帧数。
        self.missing = 0
        # 相邻有效 PTS 相等、倒退或间隔超过阈值的次数，不是丢帧数量。
        self.duplicate = 0
        self.backward = 0
        self.gaps = 0
        # 成功计算清晰度的帧数；不足 3×3 的帧不计入，也是均值的分母。
        self.sharp_count = 0
        # 有效清晰度分数的累计和，用于在结束时计算均值。
        self.sharp_sum = 0.0
        # 已测清晰度的最小值；None 表示尚无有效测量。
        self.sharp_min: float | None = None
        # 上一帧的原生 PTS（tick）；初始或上一帧 PTS 缺失时为 None。
        self.previous_pts: int | None = None
        # BLACK、BLURRY 每种连续异常最多保存一个开放区间；结束后交给调用方落库。
        # 不保存所有历史帧/区间，所以算子状态不随视频时长线性增长。
        self.active: dict[str, Finding] = {}
        # 最近一帧的宽、高（像素），用于扫描汇总；尚未处理帧时为 0。
        self.width = self.height = 0

    def consume(self, frame: DecodedFrame) -> tuple[MetricSample, list[Finding]]:
        """处理一帧并更新本次扫描的统计和连续异常状态。

        Args:
            frame: 按解码顺序传入的 RGB24 帧，包含帧号、可选时间戳、
                图像尺寸、行跨度、像素数据及可选的帧时长和损坏标记。
                同一实例应按帧顺序调用 consume，不并发修改跨帧状态。

        Returns:
            tuple[MetricSample, list[Finding]]，依次包含：

            1. 当前帧的 MetricSample（不含像素）：
               - frame_index (int): 帧索引。
               - native_pts (int | None): 原生显示时间戳，单位为 tick。
               - time_us (int | None): 录制时间，单位为微秒。
               - duration_us (int | None): 帧时长，单位为微秒。
               - corrupt (bool): 读取器是否标记该帧损坏。
               - pts_delta_us (float | None): 与上一帧的原生 PTS 间隔，单位为微秒。
               - dark_ratio (float): 暗像素占当前帧像素的比例，范围为 [0, 1]。
               - sharpness (float | None): Laplacian 方差，作为清晰度代理值。
               - black (bool): 暗像素比例是否达到黑帧阈值。
               - blurry (bool | None): 清晰度是否低于配置的模糊阈值。
               时间或清晰度不可用时相应字段为 None；未配置模糊阈值时 blurry 为 None。

            2. 本次产生的 Finding 列表；无新异常时为空。每个 Finding 包含：
               - reason (str): 异常类型，如 PTS_GAP、CORRUPT_FRAME、BLACK。
               - start_frame (int): 异常起始帧索引，包含该帧。
               - end_frame (int): 异常结束帧索引，不包含该帧。
               - start_us (int | None): 异常起始时间，单位为微秒，包含该时刻。
               - end_us (int | None): 异常结束时间，单位为微秒，不包含该时刻。
               时间边界不可靠时，start_us 和 end_us 均为 None。
               列表包含当前帧的 PTS 或损坏异常，以及刚结束的连续黑帧或模糊帧区间；
               仍在持续的区间留在算子内，结束时或调用 finish 时返回。
        """
        gray = self._to_grayscale(frame)
        dark_ratio, black = self._check_black(gray)
        sharpness, blurry = self._check_sharpness(gray)
        pts_delta_us, findings = self._check_pts(frame)
        findings.extend(self._check_corruption(frame))

        sample = MetricSample(
            frame_index=frame.reference.frame_index,
            native_pts=frame.reference.native_pts,
            time_us=frame.reference.recording_time_us,
            duration_us=frame.duration_us,
            corrupt=frame.is_corrupt,
            pts_delta_us=pts_delta_us,
            dark_ratio=dark_ratio,
            sharpness=sharpness,
            black=black,
            blurry=blurry,
        )
        self._update_statistics(frame, sample)
        findings.extend(self._update_intervals(frame, black, blurry))
        return sample, findings

    def _to_grayscale(self, frame: DecodedFrame) -> NDArray[float32]:
        """按行跨度读取 RGB24，生成黑帧与清晰度检查共用的浮点灰度图。"""
        np = self.np
        # 用 stride 显式跳过每行 padding，创建 bytes 的只读视图，不复制 RGB。
        # 后面的灰度和 Laplacian 会分配当前帧工作区，但不会跨帧保留。
        rgb = np.ndarray(
            (frame.height, frame.width, 3),
            dtype=np.uint8,
            buffer=frame.pixels,
            strides=(frame.stride_bytes, 3, 1),
        )
        # RGB BT.601 加权代理；保留浮点精度，不量化成 uint8。
        gray: NDArray[float32] = (
            rgb[:, :, 0] * np.float32(0.299)
            + rgb[:, :, 1] * np.float32(0.587)
            + rgb[:, :, 2] * np.float32(0.114)
        )
        return gray

    def _check_black(self, gray: NDArray[float32]) -> tuple[float, bool]:
        """返回暗像素比例及当前帧是否达到黑帧阈值。"""
        # 对布尔掩码求均值，即暗像素数 / 有效像素总数。
        dark_ratio = float(self.np.mean(gray <= self.config.black_pixel_threshold * 255))
        return dark_ratio, dark_ratio >= self.config.black_ratio_threshold

    def _check_sharpness(self, gray: NDArray[float32]) -> tuple[float | None, bool | None]:
        """返回 Laplacian 方差及模糊判定；像素不足或阈值未知时保留 None。"""
        if min(gray.shape) < 3:
            return None, None
        # 四邻域离散 Laplacian，只计算内部像素，排除一圈边界。
        # 必须保留浮点正负响应；先转 uint8/取绝对值会改变指标定义。
        lap = -4 * gray[1:-1, 1:-1]
        lap += gray[:-2, 1:-1]
        lap += gray[2:, 1:-1]
        lap += gray[1:-1, :-2]
        lap += gray[1:-1, 2:]
        # float64 累加方差以减少数值误差；该值受纹理、噪声和尺寸影响，
        # 未校准前不能直接解释为通用模糊概率或质量总分。
        sharpness = float(self.np.var(lap, dtype=self.np.float64))
        threshold = self.config.sharpness_threshold
        blurry = sharpness < threshold if threshold is not None else None
        return sharpness, blurry

    def _check_pts(self, frame: DecodedFrame) -> tuple[float | None, list[Finding]]:
        """检查原生相邻 PTS，更新计数和上一帧时间，并返回间隔及单帧异常。"""
        # 使用原生 PTS，不使用可能经过取整/映射的 time_us，也不预先排序。
        # 否则重复、倒序等待检测证据可能被量化或排序掩盖。
        pts = frame.reference.native_pts
        delta = None
        findings: list[Finding] = []
        if pts is None or self.time_base is None:
            self.missing += 1
        elif self.previous_pts is not None:
            # 在有理数域比较，避免浮点精度把极小差值误判成相等。
            exact = self.time_base.microseconds(pts - self.previous_pts)
            delta = float(exact)
            reason = None
            if exact == 0:
                self.duplicate += 1
                reason = "PTS_DUPLICATE"
            elif exact < 0:
                self.backward += 1
                reason = "PTS_BACKWARD"
            # 大间隔仅报告超过策略阈值，不据此推断实际丢失了多少帧。
            elif exact > self.config.pts_gap_us:
                self.gaps += 1
                reason = "PTS_GAP"
            if reason:
                findings.append(self._single(frame, reason))
        if pts is None or self.time_base is None:
            findings.append(self._single(frame, "PTS_MISSING"))
        # 缺失时间打断相邻比较，不跨缺帧猜测间隔。
        self.previous_pts = pts
        return delta, findings

    def _check_corruption(self, frame: DecodedFrame) -> list[Finding]:
        """将读取器提供的损坏标记转换为当前帧的异常记录。"""
        return [self._single(frame, "CORRUPT_FRAME")] if frame.is_corrupt else []

    def _update_statistics(self, frame: DecodedFrame, sample: MetricSample) -> None:
        """集中累计帧数、异常数和有效清晰度统计，不保留帧像素。"""
        # bool 可按 0/1 累加；None 的 blurry 不算作已发现的模糊帧。
        # finish 会另根据阈值及有效覆盖决定是否允许作出结论。
        self.count += 1
        self.width, self.height = frame.width, frame.height
        self.corrupt += sample.corrupt
        self.black += sample.black
        self.blurry += bool(sample.blurry)
        if sample.sharpness is not None:
            self.sharp_sum += sample.sharpness
            self.sharp_count += 1
            self.sharp_min = (
                sample.sharpness
                if self.sharp_min is None
                else min(self.sharp_min, sample.sharpness)
            )

    def _update_intervals(
        self, frame: DecodedFrame, black: bool, blurry: bool | None
    ) -> list[Finding]:
        """合并连续黑帧和模糊帧；返回刚结束的区间，持续中的留待后续帧或 EOF。"""
        findings: list[Finding] = []
        # 当前帧仍异常就延长开放区间；恢复正常时才输出区间。
        # 跨解码批次共享 self.active，批次边界不会人为切断同一段黑屏。
        for reason, flag in (("BLACK", black), ("BLURRY", bool(blurry))):
            previous = self.active.pop(reason, None)
            if flag:
                current = self._single(frame, reason)
                if previous is not None:
                    # 时间异常时只保留帧区间，不能构造虚假的连续时间覆盖。
                    valid = (
                        previous.start_us is not None
                        and previous.end_us is not None
                        and current.start_us is not None
                        and current.end_us is not None
                        # 容忍微秒量化造成的 1 微秒边界偏差；较大缺口或时间倒退
                        # 会使整段时间定位失效，但帧区间仍然保留。
                        and abs(current.start_us - previous.end_us) <= 1
                    )
                    current = Finding(
                        reason,
                        previous.start_frame,
                        current.end_frame,
                        previous.start_us if valid else None,
                        current.end_us if valid else None,
                    )
                self.active[reason] = current
            elif previous is not None:
                findings.append(previous)
        return findings

    @staticmethod
    def _single(frame: DecodedFrame, reason: str) -> Finding:
        # 不借用平均 FPS 补造缺失时间；未知 duration 时也不猜测区间末端。
        start = frame.reference.recording_time_us
        end = start + frame.duration_us if start is not None and frame.duration_us else None
        if start is None or end is None or start < 0:
            start = end = None
        return Finding(
            reason, frame.reference.frame_index, frame.reference.frame_index + 1, start, end
        )

    def finish(self) -> tuple[list[CheckResult], list[Finding]]:
        """只在读取器正常耗尽且资产校验完成后调用；比例明确为帧数比例。"""
        if not self.count:
            raise ValueError("EMPTY_VIDEO: no frames were delivered")
        # decode pass 只证明本次完整扫描未发现已报告的损坏，不能证明采集无丢失。
        # PTS 已发现异常时优先 fail；只有证据不足而无已知异常时才 indeterminate。
        # 黑屏占比按帧数计算，在可变帧率视频中不等同于按时长计算的占比。
        checks = [
            CheckResult(
                "decode_integrity",
                "fail" if self.corrupt else "pass",
                None,
                {
                    "decoded_frames": self.count,
                    "corrupt_frames": self.corrupt,
                    "scan_completed": 1,
                    "width": self.width,
                    "height": self.height,
                },
            ),
            CheckResult(
                "pts",
                "fail"
                if self.duplicate or self.backward or self.gaps
                else "indeterminate"
                if self.missing
                else "pass",
                "MISSING_PTS" if self.missing else None,
                {
                    "missing_count": self.missing,
                    "duplicate_count": self.duplicate,
                    "backward_count": self.backward,
                    "gap_count": self.gaps,
                },
            ),
            CheckResult(
                "black",
                "fail" if self.black else "pass",
                None,
                {"black_frames": self.black, "black_frame_ratio": self.black / self.count},
            ),
            CheckResult(
                "sharpness",
                "indeterminate"
                if self.config.sharpness_threshold is None or self.sharp_count != self.count
                else "fail"
                if self.blurry
                else "pass",
                "THRESHOLD_NOT_CONFIGURED"
                if self.config.sharpness_threshold is None
                else "INSUFFICIENT_PIXELS"
                if self.sharp_count != self.count
                else None,
                {
                    "mean": self.sharp_sum / self.sharp_count if self.sharp_count else None,
                    "min": self.sharp_min,
                    "measured_frames": self.sharp_count,
                    "blurry_frames": self.blurry
                    if self.config.sharpness_threshold is not None
                    else None,
                },
            ),
        ]
        # 最后一帧之后没有“恢复正常帧”来关闭区间，因此必须在 EOF 处排空。
        findings = list(self.active.values())
        self.active.clear()
        return checks, findings
