"""资产、录制时间轴、可选 Episode 与模态目录；不依赖 ORM 或解码库。"""

from pathlib import PurePosixPath
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from egoflow.core.contracts import (
    Contract,
    Count,
    Entity,
    Evidence,
    Extension,
    FileUri,
    FrameRate,
    NonEmpty,
    Positive,
    SemanticValue,
    Sha256,
    TimeBase,
    TimeRange,
    unknown_semantic,
)

Modality = Literal["rgb", "camera_pose", "wrist_pose"]
AssetRole = Literal["video", "trajectory", "native_annotation", "calibration", "index", "report"]


class LicenseInfo(Contract):
    """许可可明确 unknown，不能将平台许可套用到来源资产。"""

    state: Literal["declared", "unknown"] = "unknown"
    identifier: NonEmpty | None = None
    evidence: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def declared_license(self) -> Self:
        if self.state == "declared" and (self.identifier is None or not self.evidence):
            raise ValueError("declared license requires identifier and evidence")
        if self.state == "unknown" and self.identifier is not None:
            raise ValueError("unknown license cannot assert an identifier")
        return self


class Asset(Entity):
    """已计算内容身份的本地文件；元数据合法不代表文件已经通过解码质检。"""

    uri: FileUri
    media_type: NonEmpty
    sha256: Sha256
    size_bytes: Count
    managed: bool = Field(default=False, strict=True)
    license: LicenseInfo = Field(default_factory=LicenseInfo)


class SourceAssetBinding(Contract):
    """对应来源版本/资产关联，同一文件可承载多个角色。"""

    source_revision_id: UUID
    asset_id: UUID
    roles: tuple[AssetRole, ...] = Field(min_length=1)
    native_paths: tuple[NonEmpty, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_members(self) -> Self:
        if len(set(self.roles)) != len(self.roles) or len(set(self.native_paths)) != len(
            self.native_paths
        ):
            raise ValueError("roles and native paths must not contain duplicates")
        if any(
            PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts or "\\" in path
            for path in self.native_paths
        ):
            raise ValueError(
                "native paths must be source-relative portable paths without traversal"
            )
        return self


class PtsTimeline(Contract):
    """有来源证据的 PTS 时间轴；不保证帧率恒定或时间戳单调。"""

    basis: Literal["pts"] = "pts"
    origin_pts: int = Field(strict=True)
    time_base: TimeBase
    evidence: tuple[Evidence, ...] = Field(min_length=1)
    index_asset_id: UUID | None = None


class DerivedTimeline(Contract):
    """按声明帧率推导的时间轴，必须保留假设和局限，不冒充实测 PTS。"""

    basis: Literal["derived"] = "derived"
    declared_fps: FrameRate
    assumption: NonEmpty
    evidence: tuple[Evidence, ...] = Field(min_length=1)


class UnknownTimeline(Contract):
    basis: Literal["unknown"] = "unknown"
    reason: NonEmpty


Timeline = Annotated[PtsTimeline | DerivedTimeline | UnknownTimeline, Field(discriminator="basis")]


class Recording(Entity):
    """一条录制时间轴；长视频可无 Episode，时长未知不能用 0 占位。"""

    source_revision_id: UUID
    native_id: NonEmpty
    name: NonEmpty
    primary_video_asset_id: UUID
    duration_us: Positive | None = None
    timeline: Timeline
    original_split: NonEmpty | None = None
    extensions: tuple[Extension, ...] = ()


class Episode(Entity):
    """来源已有或明确创建的任务单元，区间在清单组装时与 Recording 比较。"""

    recording_id: UUID
    native_id: NonEmpty
    interval: TimeRange
    origin: Literal["source", "human"]
    original_split: NonEmpty | None = None
    extensions: tuple[Extension, ...] = ()


class VideoLocator(Contract):
    kind: Literal["video"] = "video"
    track_index: Count = 0


class Hdf5Field(Contract):
    name: NonEmpty
    path: Annotated[str, Field(pattern=r"^/.+")]


class Hdf5Locator(Contract):
    kind: Literal["hdf5"] = "hdf5"
    fields: tuple[Hdf5Field, ...] = Field(min_length=1)
    confidence_path: Annotated[str, Field(pattern=r"^/.+")] | None = None

    @model_validator(mode="after")
    def unique_fields(self) -> Self:
        if len({field.name for field in self.fields}) != len(self.fields):
            raise ValueError("HDF5 field names must be unique")
        return self


Locator = Annotated[VideoLocator | Hdf5Locator, Field(discriminator="kind")]


class FieldSpec(Contract):
    """单个样本的声明形状/类型；实际文件是否吻合由读取器和质检验证。"""

    name: NonEmpty
    dtype: NonEmpty
    sample_shape: tuple[Positive, ...] = ()


class StreamSemantics(Contract):
    """只有证据支持时才确定单位、参考系和变换方向。"""

    unit: SemanticValue = Field(default_factory=unknown_semantic)
    source_frame: SemanticValue = Field(default_factory=unknown_semantic)
    target_frame: SemanticValue = Field(default_factory=unknown_semantic)
    transform_direction: SemanticValue = Field(default_factory=unknown_semantic)
    representation: SemanticValue = Field(default_factory=unknown_semantic)


class AffineClockMapping(Contract):
    """M0 的单段时钟映射；漂移/重置的分段映射后续扩展，不能伪装为单段。"""

    native_origin_ticks: int = Field(strict=True)
    recording_origin_us: Count
    time_base: TimeBase
    basis: Literal["pts", "derived"]
    evidence: tuple[Evidence, ...] = Field(min_length=1)
    limitation: NonEmpty | None = None

    @model_validator(mode="after")
    def explicit_assumption(self) -> Self:
        if self.basis == "derived" and self.limitation is None:
            raise ValueError("derived mapping must record its assumptions/limitations")
        return self

    def recording_microseconds(self, ticks: int) -> int:
        """按数学 floor 转换样本时刻，保留原生 tick，避免负时刻被截断到零。"""
        if isinstance(ticks, bool) or not isinstance(ticks, int):
            raise ValueError("ticks must be an integer")
        value = self.time_base.microseconds(ticks - self.native_origin_ticks)
        return self.recording_origin_us + value.numerator // value.denominator


class StreamTime(Contract):
    """原生时钟与对齐证据独立于数据形状，帧数一致不等于已验证同步。"""

    clock_domain: NonEmpty
    time_base: TimeBase | None = None
    origin_ticks: int | None = Field(default=None, strict=True)
    mapping: AffineClockMapping | None = None
    unmapped_reason: NonEmpty | None = "not established by source evidence"

    @model_validator(mode="after")
    def mapping_matches_clock(self) -> Self:
        if self.mapping is None:
            if self.unmapped_reason is None:
                raise ValueError("missing clock mapping requires a reason")
        elif (
            self.unmapped_reason is not None
            or self.time_base != self.mapping.time_base
            or self.origin_ticks != self.mapping.native_origin_ticks
        ):
            raise ValueError("mapped clock needs matching origin/time base and no unmapped reason")
        return self


class Stream(Entity):
    """实际存在的流；缺失模态不创建占位实例。"""

    recording_id: UUID
    asset_id: UUID
    name: NonEmpty
    modality: Modality
    locator: Locator
    sample_count: Count | None = None
    time: StreamTime
    semantics: StreamSemantics = Field(default_factory=StreamSemantics)
    fields: tuple[FieldSpec, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def consistent_descriptor(self) -> Self:
        if (self.modality == "rgb") != isinstance(self.locator, VideoLocator):
            raise ValueError("RGB requires a video locator; M0 pose streams require HDF5")
        names = {field.name for field in self.fields}
        if len(names) != len(self.fields):
            raise ValueError("stream field names must be unique")
        if isinstance(self.locator, Hdf5Locator):
            if names != {field.name for field in self.locator.fields}:
                raise ValueError("HDF5 locator and field schema must describe the same fields")
        return self


class ModalityCapability(Contract):
    """以 Recording 为粒度声明能力，不能从来源的能力并集推断每段都有轨迹。"""

    recording_id: UUID
    modality: Modality
    state: Literal["provided", "absent", "unknown"]
    stream_ids: tuple[UUID, ...] = ()
    reason: NonEmpty | None = None

    @model_validator(mode="after")
    def consistent_capability(self) -> Self:
        if self.state == "provided":
            if not self.stream_ids or len(set(self.stream_ids)) != len(self.stream_ids):
                raise ValueError("provided modality requires distinct stream IDs")
        elif self.stream_ids or self.reason is None:
            raise ValueError("absent/unknown modality needs a reason and no streams")
        return self
