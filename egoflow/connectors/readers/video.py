"""PyAV MP4 探测与逐批 RGB24 解码；不以声明帧率替代真实 PTS。"""

from collections.abc import Generator
from dataclasses import dataclass
from fractions import Fraction

from egoflow.connectors.errors import ReadError, optional_module
from egoflow.connectors.storage.local import verified_open
from egoflow.core.contracts import TimeBase
from egoflow.datasets.contracts import Asset, Recording, Stream, VideoLocator
from egoflow.datasets.reading import (
    DecodedFrame,
    DecodedVideoBatch,
    FrameRef,
    Selection,
    VideoBatch,
    validate_batch,
    validate_selection,
)


@dataclass(frozen=True)
class VideoInfo:
    """全流扫描结果；仅保留统计，不在内存中建立整段帧索引。"""

    track_index: int
    width: int
    height: int
    sample_count: int
    time_base: TimeBase | None
    origin_pts: int | None
    duration_us: int | None
    complete_pts: bool
    corrupt_frames: int


def probe_video(asset: Asset) -> VideoInfo:
    """实际解码全流确认帧数和时长；目前只接收单视频轨 MP4。"""
    av = optional_module("av", "video")
    try:
        with verified_open(asset) as handle, av.open(handle, mode="r", format="mp4") as container:
            if len(container.streams.video) != 1:
                raise ReadError("VIDEO_TRACKS_UNSUPPORTED", "expected exactly one video track")
            track = container.streams.video[0]
            count = corrupt = 0
            width = height = 0
            origin: int | None = None
            base: Fraction | None = None
            latest_end: Fraction | None = None
            latest_pts: Fraction | None = None
            complete = True
            for frame in container.decode(track):
                count += 1
                corrupt += bool(frame.is_corrupt)
                if width and (frame.width, frame.height) != (width, height):
                    raise ReadError("VIDEO_SHAPE_CHANGED", asset.uri)
                width, height = frame.width, frame.height
                if frame.pts is None or frame.time_base is None:
                    complete = False
                    continue
                current_base = Fraction(frame.time_base)
                if base is None:
                    base, origin = current_base, int(frame.pts)
                if current_base != base:
                    raise ReadError("TIME_BASE_CHANGED", asset.uri)
                timestamp = int(frame.pts) * base
                latest_pts = max(latest_pts, timestamp) if latest_pts is not None else timestamp
                if frame.duration and frame.duration > 0:
                    end = timestamp + int(frame.duration) * base
                    latest_end = max(latest_end, end) if latest_end is not None else end
            if not count:
                raise ReadError("EMPTY_VIDEO", asset.uri)
            # 容器声明只用于补齐最后一帧边界；它必须覆盖已解码的最大 PTS。
            if track.duration and track.time_base is not None and origin is not None and base:
                start = track.start_time if track.start_time is not None else origin
                end = (int(start) + int(track.duration)) * Fraction(track.time_base)
                if latest_pts is not None and end > latest_pts:
                    latest_end = max(latest_end, end) if latest_end is not None else end
            duration = None
            if complete and latest_end is not None and origin is not None and base is not None:
                if latest_pts is not None and latest_end > latest_pts:
                    delta = (latest_end - origin * base) * 1_000_000
                    duration = -(-delta.numerator // delta.denominator)  # 正边界向上取整。
                    if duration <= 0:
                        duration = None
            return VideoInfo(
                track_index=int(track.index),
                width=width,
                height=height,
                sample_count=count,
                time_base=TimeBase(numerator=base.numerator, denominator=base.denominator)
                if base is not None
                else None,
                origin_pts=origin,
                duration_us=duration,
                complete_pts=complete,
                corrupt_frames=corrupt,
            )
    except (ReadError, OSError):
        raise
    except Exception as exc:
        raise ReadError("VIDEO_DECODE_FAILED", f"{asset.uri}: {exc}") from exc


def _duration_us(
    ticks: int | None, native_pts: int | None, timestamp: int | None, stream: Stream
) -> int | None:
    """样本时刻向下、覆盖末端向上取整；避免两个 floor 导致尾边界少一微秒。"""
    if ticks is None or ticks <= 0:
        return None
    mapping = stream.time.mapping
    if (
        mapping is not None
        and mapping.basis == "pts"
        and native_pts is not None
        and timestamp is not None
    ):
        # 先算原生末端，再映射到 Recording 的精确时间；不能先把 duration
        # 截成整数微秒再加到起点，否则 30 FPS 等分数帧率会出现边界少 1 微秒。
        end = mapping.time_base.microseconds(native_pts + ticks - mapping.native_origin_ticks)
        end += mapping.recording_origin_us
        return max(1, -(-end.numerator // end.denominator) - timestamp)
    if stream.time.time_base is not None:
        duration = stream.time.time_base.microseconds(ticks)
        return max(1, -(-duration.numerator // duration.denominator))
    return None


def iter_video(
    asset: Asset, recording: Recording, stream: Stream, selection: Selection
) -> Generator[DecodedVideoBatch, None, None]:
    """顺序解码后按 [start,end) 筛帧；预算约束交付像素，不约束 FFmpeg 内部缓存。"""
    validate_selection(selection, recording, stream)
    if not isinstance(stream.locator, VideoLocator) or stream.asset_id != asset.id:
        raise ReadError("STREAM_MISMATCH", stream.name)
    av = optional_module("av", "video")
    # 这里只缓存当前交付批次，既不建立全视频像素列表，也不缓存完整 PTS 索引。
    frames: list[DecodedFrame] = []
    payload = 0

    def batch() -> DecodedVideoBatch:
        refs = VideoBatch(
            selection=selection,
            time_base=stream.time.time_base,
            frames=tuple(frame.reference for frame in frames),
        )
        validate_batch(selection, recording, stream, refs)
        return DecodedVideoBatch(references=refs, frames=tuple(frames))

    try:
        # verified_open 读取前校验哈希，退出时再检查文件变化；质检服务只有在
        # 此上下文正常退出后才允许发布完整扫描汇总。
        with verified_open(asset) as handle, av.open(handle, mode="r", format="mp4") as container:
            track = container.streams[stream.locator.track_index]
            # index 是解码器输出的画面序号；PTS 是显示时间，两者不可互相替代。
            # 读取到结尾会交付解码器中延迟输出的尾帧；不使用跳关键帧的快捷路径。
            for index, frame in enumerate(container.decode(track)):
                native = int(frame.pts) if frame.pts is not None else None
                actual_base = (
                    TimeBase(
                        numerator=frame.time_base.numerator, denominator=frame.time_base.denominator
                    )
                    if frame.time_base is not None
                    else None
                )
                if actual_base != stream.time.time_base:
                    raise ReadError("TIME_BASE_CHANGED", asset.uri)
                if (
                    len(stream.fields) != 1
                    or stream.fields[0].name != "rgb"
                    or stream.fields[0].dtype != "uint8"
                    or stream.fields[0].sample_shape != (frame.height, frame.width, 3)
                ):
                    raise ReadError("VIDEO_SCHEMA_CHANGED", stream.name)
                # 仅使用来源中已有证据的时钟映射；未知时间保留 None。
                # 统一录制时间用于定位，原生 PTS 也保留给算子检查异常。
                timestamp = None
                if stream.time.mapping is not None:
                    ticks = index if stream.time.mapping.basis == "derived" else native
                    if ticks is not None:
                        timestamp = stream.time.mapping.recording_microseconds(ticks)
                # 当前区间读取仍从头解码后筛选，不是关键帧 seek；完整质检不设 interval。
                if selection.interval is not None:
                    if timestamp is None:
                        raise ReadError("MISSING_PTS", f"frame {index}")
                    if not selection.interval.start_us <= timestamp < selection.interval.end_us:
                        continue
                if frame.width * frame.height * 3 > selection.max_bytes:
                    raise ReadError("BUDGET_TOO_SMALL", "one RGB frame exceeds max_bytes")
                # RGB 有效像素大小只是下界；FFmpeg 可能为行对齐分配 padding。
                rgb = frame.to_rgb()
                plane = rgb.planes[0]
                size = int(plane.buffer_size)
                if size > selection.max_bytes:
                    raise ReadError("BUDGET_TOO_SMALL", "one padded RGB frame exceeds max_bytes")
                if frames and (
                    len(frames) >= selection.max_samples or payload + size > selection.max_bytes
                ):
                    # yield 期间暂停读取，形成自然背压；消费方拿到批次后必须及时释放。
                    # 返回后清空本地批次引用，但调用方保留旧 batch 仍会延长像素生命周期。
                    yield batch()
                    frames.clear()
                    payload = 0
                frames.append(
                    DecodedFrame(
                        reference=FrameRef(
                            frame_index=index, native_pts=native, recording_time_us=timestamp
                        ),
                        width=int(rgb.width),
                        height=int(rgb.height),
                        stride_bytes=int(plane.line_size),
                        pixels=bytes(plane),
                        # 损坏是当前帧的原生证据，不能因成功转成 RGB 就忽略它。
                        is_corrupt=bool(frame.is_corrupt),
                        duration_us=_duration_us(
                            int(frame.duration) if frame.duration else None,
                            native,
                            timestamp,
                            stream,
                        ),
                    )
                )
                payload += size
            # 正常 EOF 时还要交付不足一个批次的尾部；异常中断时本地尚未
            # yield 的缓冲帧不会计入应用层“成功处理帧数”。
            if frames:
                yield batch()
    except ReadError:
        raise
    except Exception as exc:
        raise ReadError("VIDEO_READ_FAILED", f"{asset.uri}: {exc}") from exc
