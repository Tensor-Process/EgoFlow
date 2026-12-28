"""统一读取请求、视频引用/运行时像素及有界轨迹批次；不依赖原生格式库。"""

import math
from dataclasses import dataclass
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    Field,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    StrictBool,
    StrictInt,
    model_serializer,
    model_validator,
)

from egoflow.core.contracts import Contract, Count, NonEmpty, TimeBase, TimeRange
from egoflow.core.video import DecodedFrame as DecodedFrame
from egoflow.core.video import FrameRef as FrameRef
from egoflow.datasets.contracts import Recording, Stream


class Selection(Contract):
    """固定来源版本和单条流。interval=None 用于有界全流/异常时间轴检查。"""

    source_revision_id: UUID
    recording_id: UUID
    stream_id: UUID
    interval: TimeRange | None = None
    fields: tuple[NonEmpty, ...] = ()
    allow_derived_time: StrictBool = False
    max_samples: Annotated[StrictInt, Field(ge=1, le=4096)] = 64
    max_bytes: Annotated[StrictInt, Field(ge=1, le=256 * 1024 * 1024)] = 16 * 1024 * 1024

    @model_validator(mode="after")
    def unique_fields(self) -> Self:
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("selection fields must be distinct")
        return self


class BatchSummary(Contract):
    """可发给 API/Agent 的批次描述，不携带帧像素或轨迹数组。"""

    selection: Selection
    kind: Literal["video_refs", "trajectory"]
    sample_count: Count
    payload_bytes: Count


class VideoBatch(Contract):
    kind: Literal["video_refs"] = "video_refs"
    selection: Selection
    time_base: TimeBase | None = None
    frames: tuple[FrameRef, ...]

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if len(self.frames) > self.selection.max_samples:
            raise ValueError("video reference batch exceeds sample budget")
        return self

    def summary(self) -> BatchSummary:
        """该类型只含引用，解码像素 payload 为 0；不代表解码器无需内存预算。"""
        return BatchSummary(
            selection=self.selection, kind=self.kind, sample_count=len(self.frames), payload_bytes=0
        )


# 允许原始 NaN/Infinity 进入内存批次，供质检生成证据；不允许默默变成 JSON null。
RawNumber = Annotated[float, Field(strict=True, allow_inf_nan=True)]


class TrajectoryBatch(Contract):
    """有界、按行展开的运行时数值批次；valid_mask 按样本/字段，而非元素排列。"""

    kind: Literal["trajectory"] = "trajectory"
    selection: Selection
    fields: tuple[NonEmpty, ...] = Field(min_length=1)
    time_base: TimeBase | None = None
    native_ticks: tuple[StrictInt | None, ...]
    recording_times_us: tuple[StrictInt | None, ...]
    sample_indices: tuple[Count, ...] | None = None
    values: tuple[tuple[RawNumber, ...], ...]
    valid_mask: tuple[tuple[StrictBool, ...], ...]
    confidence: tuple[RawNumber, ...] | None = None

    @model_validator(mode="after")
    def consistent_arrays(self) -> Self:
        n = len(self.values)
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("batch fields must be distinct")
        if any(
            len(values) != n
            for values in (self.native_ticks, self.recording_times_us, self.valid_mask)
        ):
            raise ValueError("timestamps, values and masks must have equal sample counts")
        if self.confidence is not None and len(self.confidence) != n:
            raise ValueError("confidence must be missing or have one value per sample")
        if self.sample_indices is not None and len(self.sample_indices) != n:
            raise ValueError("sample_indices must be missing or have one index per sample")
        if n and (
            not self.values[0] or any(len(row) != len(self.values[0]) for row in self.values)
        ):
            raise ValueError("numeric batch must be rectangular with non-empty rows")
        if any(len(row) != len(self.fields) for row in self.valid_mask):
            raise ValueError("valid_mask must have shape (samples, fields)")
        if (
            n > self.selection.max_samples
            or self.summary().payload_bytes > self.selection.max_bytes
        ):
            raise ValueError("trajectory batch exceeds sample or numeric payload budget")
        return self

    def summary(self) -> BatchSummary:
        """估算 float64 值、布尔 mask、int64 时间和置信度的 payload，不估算 Python RSS。"""
        n = len(self.values)
        value_count = sum(len(row) for row in self.values)
        size = value_count * 8 + n * (len(self.fields) + 16)
        if self.confidence is not None:
            size += n * 8
        if self.sample_indices is not None:
            size += n * 8
        return BatchSummary(
            selection=self.selection, kind=self.kind, sample_count=n, payload_bytes=size
        )

    @model_serializer(mode="wrap")
    def runtime_only(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> object:
        """大数组和非有限原值不进入 JSON；API 使用 summary 和固定的流引用。"""
        if info.mode == "json":
            raise ValueError("trajectory values are runtime-only; serialize summary() instead")
        return handler(self)


StreamBatch = VideoBatch | TrajectoryBatch


@dataclass(frozen=True)
class DecodedVideoBatch:
    """像素不进入清单/API；references 可继续由既有 validate_batch 检查。"""

    references: VideoBatch
    frames: tuple[DecodedFrame, ...]

    def __post_init__(self) -> None:
        if tuple(frame.reference for frame in self.frames) != self.references.frames:
            raise ValueError("decoded frames and references must match")
        if self.summary().payload_bytes > self.references.selection.max_bytes:
            raise ValueError("decoded batch exceeds pixel payload budget")

    def summary(self) -> BatchSummary:
        """像素预算按实际缓冲区计数，包括行尾 padding，不等于进程总 RSS。"""
        return BatchSummary(
            selection=self.references.selection,
            kind="video_refs",
            sample_count=len(self.frames),
            payload_bytes=sum(len(frame.pixels) for frame in self.frames),
        )


def validate_selection(selection: Selection, recording: Recording, stream: Stream) -> None:
    """结合目录校验请求归属和可读取范围；不检查磁盘内容或执行读取。"""
    if selection.source_revision_id != recording.source_revision_id:
        raise ValueError("selection references another source revision")
    if selection.recording_id != recording.id or stream.recording_id != recording.id:
        raise ValueError("selection and stream must belong to the selected recording")
    if selection.stream_id != stream.id:
        raise ValueError("selection references another stream")
    if not set(selection.fields).issubset({field.name for field in stream.fields}):
        raise ValueError("selection contains unknown fields")
    if selection.interval is not None:
        if recording.duration_us is None or selection.interval.end_us > recording.duration_us:
            raise ValueError("requested interval has no supported recording upper bound")
        if stream.time.mapping is None:
            raise ValueError("interval reads require an evidenced stream-to-recording mapping")
        if stream.time.mapping.basis == "derived" and not selection.allow_derived_time:
            raise ValueError("derived clock mapping requires explicit caller opt-in")


def validate_batch(
    selection: Selection, recording: Recording, stream: Stream, batch: StreamBatch
) -> None:
    """校验读取结果形状与请求一致；保留重复/倒序时间、NaN 和异常置信度给质检。"""
    validate_selection(selection, recording, stream)
    if batch.selection != selection or batch.time_base != stream.time.time_base:
        raise ValueError("batch request or native time base does not match stream")
    if (stream.modality == "rgb") != isinstance(batch, VideoBatch):
        raise ValueError("batch type does not match selected modality")
    if isinstance(batch, TrajectoryBatch):
        expected_fields = selection.fields or tuple(field.name for field in stream.fields)
        if batch.fields != expected_fields:
            raise ValueError("batch field order does not match selection")
        fields = {field.name: field for field in stream.fields}
        width = sum(math.prod(fields[name].sample_shape) for name in expected_fields)
        if any(len(row) != width for row in batch.values):
            raise ValueError("numeric row width does not match selected field shapes")
        times = batch.recording_times_us
        ticks = batch.native_ticks
    else:
        times = tuple(frame.recording_time_us for frame in batch.frames)
        ticks = tuple(
            frame.frame_index
            if stream.time.mapping and stream.time.mapping.basis == "derived"
            else frame.native_pts
            for frame in batch.frames
        )
    if stream.time.mapping is not None:
        for native, timestamp in zip(ticks, times, strict=True):
            if timestamp is not None:
                if (
                    native is None
                    or stream.time.mapping.recording_microseconds(native) != timestamp
                ):
                    raise ValueError("recording timestamp disagrees with evidenced clock mapping")
    if selection.interval is not None:
        for timestamp in times:
            if timestamp is None or not (
                selection.interval.start_us <= timestamp < selection.interval.end_us
            ):
                raise ValueError(
                    "batch timestamp is unknown or outside requested half-open interval"
                )
