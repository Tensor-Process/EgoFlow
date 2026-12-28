"""导入意图、来源草稿与可发布清单；不包含适配器实现或持久化副作用。"""

from collections.abc import Iterator
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    ConfigDict,
    Field,
    RootModel,
    SerializationInfo,
    SerializerFunctionWrapHandler,
    StrictBool,
    model_serializer,
    model_validator,
)

from egoflow.core.contracts import (
    Contract,
    Entity,
    Evidence,
    Extension,
    FileUri,
    NonEmpty,
    Positive,
    Sha256,
    ValidationIssue,
    content_digest,
)
from egoflow.datasets.contracts import (
    Asset,
    Episode,
    ModalityCapability,
    PtsTimeline,
    Recording,
    SourceAssetBinding,
    Stream,
)


class RawVideoOptions(Contract):
    include: tuple[NonEmpty, ...] = Field(default=("*.mp4",), min_length=1)
    recursive: StrictBool = False
    grouping: Literal["recording_per_file"] = "recording_per_file"


class EgoDexOptions(Contract):
    declared_split: NonEmpty | None = None
    split_evidence: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def split_needs_evidence(self) -> Self:
        if self.declared_split is not None and not self.split_evidence:
            raise ValueError("declared split requires provenance evidence")
        return self


class RawVideoSpec(Contract):
    spec_version: Literal["0.1"] = "0.1"
    adapter: Literal["raw_video"] = "raw_video"
    adapter_version: NonEmpty
    uri: FileUri
    options: RawVideoOptions = Field(default_factory=RawVideoOptions)


class EgoDexSpec(Contract):
    spec_version: Literal["0.1"] = "0.1"
    adapter: Literal["egodex"] = "egodex"
    adapter_version: NonEmpty
    uri: FileUri
    options: EgoDexOptions = Field(default_factory=EgoDexOptions)


type SourceSpec = Annotated[RawVideoSpec | EgoDexSpec, Field(discriminator="adapter")]


class SourceSpecModel(RootModel[SourceSpec]):
    """为联合类型提供类型安全的解析和 Schema 入口，序列化时不增加外层字段。"""

    model_config = ConfigDict(frozen=True)


class Source(Entity):
    """来源的稳定身份；发布清单会固定当时的来源描述，不查询可变的最新行。"""

    name: NonEmpty
    kind: Literal["raw_video", "structured_dataset"]
    adapter_name: NonEmpty
    origin_uri: FileUri
    external_dataset_id: NonEmpty | None = None
    extensions: tuple[Extension, ...] = ()


class ComponentVersion(Contract):
    kind: Literal["storage", "reader", "adapter"]
    name: NonEmpty
    version: NonEmpty


class FieldMapping(Contract):
    """保留来源路径到统一字段的解释；实际值转换由显式处理步骤完成。"""

    source_field: NonEmpty
    target_field: NonEmpty
    evidence: tuple[Evidence, ...] = Field(min_length=1)


class SourceRevisionDraft(Entity):
    """可不完整的探测结果。该类型本身不承诺引用完整或文件已经可读。"""

    source: Source
    revision_no: Positive
    spec: SourceSpec
    upstream_revision: NonEmpty | None = None
    assets: tuple[Asset, ...] = ()
    bindings: tuple[SourceAssetBinding, ...] = ()
    recordings: tuple[Recording, ...] = ()
    episodes: tuple[Episode, ...] = ()
    streams: tuple[Stream, ...] = ()
    capabilities: tuple[ModalityCapability, ...] = ()
    components: tuple[ComponentVersion, ...] = ()
    mapping: tuple[FieldMapping, ...] = ()
    issues: tuple[ValidationIssue, ...] = ()

    @model_validator(mode="after")
    def adapter_matches_source(self) -> Self:
        kind = "raw_video" if self.spec.adapter == "raw_video" else "structured_dataset"
        if self.source.kind != kind or self.source.adapter_name != self.spec.adapter:
            raise ValueError("source category and adapter must match the import spec")
        return self


def _index[T: Entity](items: tuple[T, ...]) -> dict[UUID, T]:
    """建立实体索引并拒绝重复平台 ID，而不是字典覆盖后悄悄丢数据。"""
    result = {item.id: item for item in items}
    if len(result) != len(items):
        raise ValueError("duplicate entity IDs in manifest")
    return result


def _evidence(value: object) -> Iterator[Evidence]:
    """只遍历实际类型化证据，不把扩展 JSON 中相似的键误当成平台外键。"""
    if isinstance(value, Evidence):
        yield value
    elif isinstance(value, Contract):
        for name in type(value).model_fields:
            yield from _evidence(getattr(value, name))
    elif isinstance(value, tuple):
        for item in value:
            yield from _evidence(item)


class SourceManifest(SourceRevisionDraft):
    """已完成结构验证的来源清单；不替代真实文件校验与数值/视频质量检查。"""

    schema_version: Literal["0.1"] = "0.1"

    @model_validator(mode="after")
    def validate_graph(self) -> Self:
        """校验同源引用、区间、模态能力及主视频，不根据文件名或数组形状猜语义。"""
        if not self.assets or not self.recordings:
            raise ValueError("manifest requires assets and recordings")
        if any(issue.severity == "error" for issue in self.issues):
            raise ValueError("manifest contains blocking integrity issues")
        assets = _index(self.assets)
        recordings = _index(self.recordings)
        _index(self.episodes)
        streams = _index(self.streams)
        bindings = {binding.asset_id: binding for binding in self.bindings}
        if len(bindings) != len(self.bindings) or set(bindings) != set(assets):
            raise ValueError("each asset must have exactly one source binding")
        if any(binding.source_revision_id != self.id for binding in self.bindings):
            raise ValueError("asset binding belongs to another source revision")
        if len({record.native_id for record in self.recordings}) != len(self.recordings):
            raise ValueError("recording native IDs must be unique within the revision")
        for record in self.recordings:
            if record.source_revision_id != self.id:
                raise ValueError("recording belongs to another source revision")
            asset = assets.get(record.primary_video_asset_id)
            if asset is None or "video" not in bindings[asset.id].roles:
                raise ValueError("recording primary video is not a bound video asset")
            if not asset.media_type.startswith("video/"):
                raise ValueError("primary video asset has a non-video media type")
            if (
                isinstance(record.timeline, PtsTimeline)
                and record.timeline.index_asset_id is not None
            ):
                index_id = record.timeline.index_asset_id
                if index_id not in bindings or "index" not in bindings[index_id].roles:
                    raise ValueError("timeline index is not a bound index asset")
        episode_keys: set[tuple[UUID, str]] = set()
        for episode in self.episodes:
            episode_recording = recordings.get(episode.recording_id)
            if episode_recording is None:
                raise ValueError("episode references an unknown recording")
            key = (episode.recording_id, episode.native_id)
            if key in episode_keys:
                raise ValueError("duplicate episode native ID within recording")
            episode_keys.add(key)
            if (
                episode_recording.duration_us is None
                or episode.interval.end_us > episode_recording.duration_us
            ):
                raise ValueError("episode interval has no verified upper bound in recording")
            if episode_recording.original_split and episode.original_split:
                if episode_recording.original_split != episode.original_split:
                    raise ValueError("episode and recording original splits conflict")
        stream_keys: set[tuple[UUID, str]] = set()
        for stream in self.streams:
            if stream.recording_id not in recordings or stream.asset_id not in assets:
                raise ValueError("stream references an unknown recording or asset")
            key = (stream.recording_id, stream.name)
            if key in stream_keys:
                raise ValueError("duplicate stream name within recording")
            stream_keys.add(key)
            required_role = "video" if stream.modality == "rgb" else "trajectory"
            if required_role not in bindings[stream.asset_id].roles:
                raise ValueError("stream asset role does not match modality")
        for record in self.recordings:
            if not any(
                stream.recording_id == record.id
                and stream.modality == "rgb"
                and stream.asset_id == record.primary_video_asset_id
                for stream in self.streams
            ):
                raise ValueError("recording requires its primary RGB stream")
        expected = {
            (record.id, kind)
            for record in self.recordings
            for kind in ("rgb", "camera_pose", "wrist_pose")
        }
        actual = {(item.recording_id, item.modality) for item in self.capabilities}
        if actual != expected or len(actual) != len(self.capabilities):
            raise ValueError("declare each M0 modality exactly once for every recording")
        for capability in self.capabilities:
            present = {
                stream.id
                for stream in streams.values()
                if stream.recording_id == capability.recording_id
                and stream.modality == capability.modality
            }
            if set(capability.stream_ids) != present:
                raise ValueError("modality capability does not match actual stream references")
            if present and capability.state != "provided":
                raise ValueError("an existing stream must be declared provided")
        components = {(item.kind, item.name): item.version for item in self.components}
        if len(components) != len(self.components):
            raise ValueError("duplicate component identities")
        if components.get(("adapter", self.spec.adapter)) != self.spec.adapter_version:
            raise ValueError("manifest must pin the selected adapter version")
        if any(
            item.asset_id is not None and item.asset_id not in assets for item in _evidence(self)
        ):
            raise ValueError("evidence references an asset outside the source manifest")
        return self


class PublishedSourceRevision(Contract):
    """发布凭据与内容摘要；生成文件、核对哈希及落库由目录发布服务执行。"""

    state: Literal["published"] = "published"
    manifest: SourceManifest
    manifest_asset_id: UUID
    validation_report_asset_id: UUID
    manifest_sha256: Sha256

    @model_validator(mode="after")
    def validated_integrity(self) -> Self:
        self.verify_integrity()
        return self

    def verify_integrity(self) -> None:
        """重验整个清单并核对摘要；不能相信浅冻结嵌套 JSON 从未变化。"""
        manifest = SourceManifest.model_validate_json(self.manifest.model_dump_json())
        if content_digest(manifest.model_dump(mode="json")) != self.manifest_sha256:
            raise ValueError("source manifest content does not match its SHA-256")
        if self.manifest_asset_id == self.validation_report_asset_id:
            raise ValueError("manifest and validation report must be distinct assets")
        if self.manifest_asset_id in {asset.id for asset in manifest.assets}:
            raise ValueError("manifest must not include itself in its content hash")

    @model_serializer(mode="wrap")
    def guarded_serialization(
        self, handler: SerializerFunctionWrapHandler, info: SerializationInfo
    ) -> object:
        """输出前再次校验，防止嵌套扩展被修改后仍携带旧摘要导出。"""
        self.verify_integrity()
        return handler(self)
