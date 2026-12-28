"""读取器和算子共用的帧协议；不依赖目录、数据库或格式库。"""

from dataclasses import dataclass
from typing import Literal

from pydantic import StrictInt

from egoflow.core.contracts import Contract, Count


class FrameRef(Contract):
    """帧定位和原生时间证据；异常/未知时间不填成 0，不包含解码像素。"""

    # 解码输出帧号用于无可靠时间戳时定位，不能默认除以 FPS 当作真实时间。
    frame_index: Count
    native_pts: StrictInt | None = None
    recording_time_us: StrictInt | None = None


@dataclass(frozen=True)
class DecodedFrame:
    """运行时 RGB24 像素；每行前 width*3 字节有效，stride_bytes 包含行尾 padding。"""

    # 像素只属于运行时对象；目录/API 传帧引用与标量，不序列化整个 pixels。
    reference: FrameRef
    width: int
    height: int
    # 下一行的字节偏移；可能大于 width * 3，有效 RGB 像素后面的字节是 padding。
    stride_bytes: int
    pixels: bytes
    pixel_format: Literal["rgb24"] = "rgb24"
    is_corrupt: bool = False
    # 来源时长证据不足时为空；用于区间末端定位，不用平均帧率补齐。
    duration_us: int | None = None

    def __post_init__(self) -> None:
        if (
            self.width <= 0
            or self.height <= 0
            or self.pixel_format != "rgb24"
            or not isinstance(self.is_corrupt, bool)
            or (self.duration_us is not None and self.duration_us <= 0)
            or self.stride_bytes < self.width * 3
            or len(self.pixels) != self.height * self.stride_bytes
        ):
            raise ValueError("RGB24 buffer does not match dimensions/stride")
