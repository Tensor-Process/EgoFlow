"""两个本地来源适配器：共享存储/格式读取器，分别保留来源业务边界。"""

from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from egoflow.connectors.contracts import (
    ComponentVersion,
    EgoDexSpec,
    FieldMapping,
    RawVideoSpec,
    Source,
    SourceManifest,
    SourceRevisionDraft,
    SourceSpec,
)
from egoflow.connectors.errors import ReadError
from egoflow.connectors.readers.egodex import description_key
from egoflow.connectors.readers.hdf5 import probe_hdf5
from egoflow.connectors.readers.video import VideoInfo, probe_video
from egoflow.connectors.storage.local import (
    VIDEO_MEDIA_TYPES,
    discover_videos,
    inspect_asset,
    local_path,
)
from egoflow.core.contracts import Evidence, Extension, TimeRange, ValidationIssue
from egoflow.datasets.contracts import (
    AffineClockMapping,
    Asset,
    Episode,
    FieldSpec,
    Hdf5Field,
    Hdf5Locator,
    Modality,
    ModalityCapability,
    PtsTimeline,
    Recording,
    SourceAssetBinding,
    Stream,
    StreamTime,
    UnknownTimeline,
    VideoLocator,
)

ADAPTER_VERSION = "0.1"


def _video_entities(
    asset: Asset, info: VideoInfo, revision_id: UUID, native_id: str, now: datetime
) -> tuple[Recording, Stream]:
    """只有 PTS 和 time_base 有证据时建立视频到录制的时钟映射。"""
    record_id = uuid5(revision_id, native_id)
    evidence = Evidence(
        kind="file",
        reference=f"{asset.uri}#video-track={info.track_index}",
        description="PyAV full decode: native frame PTS/time_base and frame/container end boundary",
        asset_id=asset.id,
    )
    timeline: PtsTimeline | UnknownTimeline = UnknownTimeline(reason="PTS unavailable")
    clock = StreamTime(clock_domain=f"mp4:{asset.id}", time_base=info.time_base)
    if info.origin_pts is not None and info.time_base is not None:
        timeline = PtsTimeline(
            origin_pts=info.origin_pts, time_base=info.time_base, evidence=(evidence,)
        )
        clock = StreamTime(
            clock_domain=f"mp4:{asset.id}",
            time_base=info.time_base,
            origin_ticks=info.origin_pts,
            mapping=AffineClockMapping(
                native_origin_ticks=info.origin_pts,
                recording_origin_us=0,
                time_base=info.time_base,
                basis="pts",
                evidence=(evidence,),
            ),
            unmapped_reason=None,
        )
    record = Recording(
        id=record_id,
        created_at=now,
        source_revision_id=revision_id,
        native_id=native_id,
        name=native_id,
        primary_video_asset_id=asset.id,
        duration_us=info.duration_us,
        timeline=timeline,
    )
    stream = Stream(
        id=uuid5(record_id, "rgb"),
        created_at=now,
        recording_id=record_id,
        asset_id=asset.id,
        name="rgb",
        modality="rgb",
        locator=VideoLocator(track_index=info.track_index),
        sample_count=info.sample_count,
        time=clock,
        fields=(FieldSpec(name="rgb", dtype="uint8", sample_shape=(info.height, info.width, 3)),),
    )
    return record, stream


def _egodex_entities(
    path: Path, record: Recording, spec: EgoDexSpec, now: datetime, video_frames: int | None
) -> tuple[Asset, Recording, Episode, tuple[Stream, ...], tuple[FieldMapping, ...]]:
    """配对 HDF5，保留根属性和内参；来源描述不升级成人工审核标签。"""
    paired = path.with_suffix(".hdf5")
    if not paired.is_file():
        raise ReadError("PAIRED_ASSET_MISSING", str(paired))
    asset = inspect_asset(paired, "application/x-hdf5", now)
    info = probe_hdf5(asset, video_frames=video_frames)
    record = record.model_copy(
        update={
            "original_split": spec.options.declared_split,
            "extensions": (
                Extension(
                    namespace="egodex",
                    key="source_metadata",
                    value={
                        "asset_id": str(asset.id),
                        "root_attributes": info.attributes,
                        "camera_intrinsic": info.intrinsic,
                        "transform_names": list(info.transform_names),
                        "confidence_names": list(info.confidence_names),
                        "description_key": description_key(info.attributes),
                    },
                ),
            ),
        }
    )
    if record.duration_us is None:
        raise ReadError("EPISODE_BOUNDARY_UNKNOWN", str(path))
    episode = Episode(
        id=uuid5(record.id, "source_episode"),
        created_at=now,
        recording_id=record.id,
        native_id=record.native_id,
        interval=TimeRange(start_us=0, end_us=record.duration_us),
        origin="source",
        original_split=record.original_split,
    )
    streams: list[Stream] = []
    mappings: list[FieldMapping] = []
    for pose in info.poses:
        stream = Stream(
            id=uuid5(record.id, pose.name),
            created_at=now,
            recording_id=record.id,
            asset_id=asset.id,
            name=pose.name,
            modality="camera_pose" if pose.name == "camera" else "wrist_pose",
            locator=Hdf5Locator(
                fields=(Hdf5Field(name="transform", path=pose.path),),
                confidence_path=pose.confidence_path,
            ),
            sample_count=pose.sample_count,
            time=StreamTime(
                clock_domain=f"hdf5:{asset.id}:{pose.name}:sample_index",
                unmapped_reason=(
                    "No verified HDF5 timestamps or video clock mapping; "
                    "row counts do not prove sync"
                ),
            ),
            fields=(pose.field,),
        )
        streams.append(stream)
        mappings.append(
            FieldMapping(
                source_field=f"{asset.uri}#{pose.path}",
                target_field=f"stream:{stream.id}:transform",
                evidence=(
                    Evidence(
                        kind="file",
                        reference=f"{asset.uri}#{pose.path}",
                        asset_id=asset.id,
                        description=(
                            "Original dataset key and (N,4,4) numeric layout; "
                            "units/frames/direction unverified"
                        ),
                    ),
                ),
            )
        )
    return asset, record, episode, tuple(streams), tuple(mappings)


def inspect_source(spec: SourceSpec, *, strict_egodex: bool = False) -> SourceRevisionDraft:
    """执行只读探测。单文件支持精确选一个样本；EgoDex 目录递归找配对，不静默跳错。"""
    if spec.adapter_version != ADAPTER_VERSION:
        raise ReadError("ADAPTER_VERSION_UNSUPPORTED", spec.adapter_version)
    root = local_path(spec.uri).resolve(strict=True)
    now = datetime.now(UTC)
    source = Source(
        id=uuid5(NAMESPACE_URL, f"{spec.adapter}:{root.as_uri()}"),
        created_at=now,
        name=root.name,
        kind="raw_video" if isinstance(spec, RawVideoSpec) else "structured_dataset",
        adapter_name=spec.adapter,
        origin_uri=root.as_uri(),
    )
    # 每次探测是独立草稿，不声称已完成持久化导入幂等或正式发布。
    revision_id = uuid4()
    assets: list[Asset] = []
    bindings: list[SourceAssetBinding] = []
    recordings: list[Recording] = []
    episodes: list[Episode] = []
    streams: list[Stream] = []
    capabilities: list[ModalityCapability] = []
    mappings: list[FieldMapping] = []
    issues: list[ValidationIssue] = []
    try:
        paths = discover_videos(
            spec.uri,
            spec.options.include if isinstance(spec, RawVideoSpec) else ("*.mp4",),
            recursive=spec.options.recursive if isinstance(spec, RawVideoSpec) else True,
            suffixes=tuple(VIDEO_MEDIA_TYPES) if isinstance(spec, RawVideoSpec) else (".mp4",),
        )
        if isinstance(spec, EgoDexSpec) and root.is_dir():
            video_stems = {path.with_suffix("") for path in paths}
            for path in sorted(root.rglob("*.hdf5")):
                if path.resolve().with_suffix("") not in video_stems:
                    issues.append(
                        ValidationIssue(
                            code="PAIRED_ASSET_MISSING",
                            severity="error",
                            message=f"No MP4 for {path}",
                        )
                    )
    except (ReadError, OSError) as exc:
        paths = ()
        issues.append(_issue(exc, str(root)))
    base = root if root.is_dir() else root.parent
    for path in paths:
        try:
            video_asset = inspect_asset(path, VIDEO_MEDIA_TYPES[path.suffix.lower()], now)
            info = probe_video(video_asset)
            relative = path.relative_to(base).as_posix()
            native_id = str(Path(relative).with_suffix(""))
            if isinstance(spec, EgoDexSpec) and root.is_file():
                native_id = f"{path.parent.name}/{path.stem}"
            record, rgb = _video_entities(video_asset, info, revision_id, native_id, now)
            row_assets = [video_asset]
            row_streams = [rgb]
            row_mappings: tuple[FieldMapping, ...] = ()
            episode = None
            if isinstance(spec, EgoDexSpec):
                hdf5_asset, record, episode, poses, row_mappings = _egodex_entities(
                    path, record, spec, now, info.sample_count if strict_egodex else None
                )
                row_assets.append(hdf5_asset)
                row_streams.extend(poses)
            if not info.complete_pts:
                issues.append(
                    ValidationIssue(
                        code="MISSING_PTS",
                        severity="warning",
                        message=f"Incomplete PTS: {relative}",
                        entity_id=record.id,
                    )
                )
            if info.corrupt_frames:
                raise ReadError("CORRUPT_VIDEO", relative)
            assets.extend(row_assets)
            for asset in row_assets:
                bindings.append(
                    SourceAssetBinding(
                        source_revision_id=revision_id,
                        asset_id=asset.id,
                        roles=("video",)
                        if asset.id == video_asset.id
                        else ("trajectory", "native_annotation", "calibration"),
                        native_paths=(local_path(asset.uri).relative_to(base).as_posix(),),
                    )
                )
            recordings.append(record)
            streams.extend(row_streams)
            mappings.extend(row_mappings)
            if episode is not None:
                episodes.append(episode)
            for modality in ("rgb", "camera_pose", "wrist_pose"):
                ids = tuple(stream.id for stream in row_streams if stream.modality == modality)
                kind: Modality = modality  # 三种模态逐录制声明，不以整个来源的并集代替。
                capabilities.append(
                    ModalityCapability(
                        recording_id=record.id,
                        modality=kind,
                        state="provided" if ids else "absent",
                        stream_ids=ids,
                        reason=None if ids else "No matching modality field in selected input",
                    )
                )
        except (ReadError, OSError, ValueError) as exc:
            issues.append(_issue(exc, str(path)))
    readers: list[ComponentVersion] = []
    for package, name in (("av", "pyav"), ("h5py", "h5py")):
        if not paths or (package == "h5py" and isinstance(spec, RawVideoSpec)):
            continue
        try:
            readers.append(ComponentVersion(kind="reader", name=name, version=version(package)))
        except PackageNotFoundError:
            pass  # 读取器已在 issues 中报告依赖缺失，不能在构造草稿时再次抛错。
    return SourceRevisionDraft(
        id=revision_id,
        created_at=now,
        source=source,
        revision_no=1,
        spec=spec,
        assets=tuple(assets),
        bindings=tuple(bindings),
        recordings=tuple(recordings),
        episodes=tuple(episodes),
        streams=tuple(streams),
        capabilities=tuple(capabilities),
        components=(
            ComponentVersion(kind="storage", name="local", version=ADAPTER_VERSION),
            ComponentVersion(kind="adapter", name=spec.adapter, version=ADAPTER_VERSION),
            *readers,
        ),
        mapping=tuple(mappings),
        issues=tuple(issues),
    )


def _issue(exc: Exception, path: str) -> ValidationIssue:
    """把单文件失败变成阻断清单的结构化证据；其余可读录制仍可用于排查。"""
    return ValidationIssue(
        code=exc.code if isinstance(exc, ReadError) else "SOURCE_READ_FAILED",
        severity="error",
        message=f"{path}: {exc}",
    )


def validate_source(draft: SourceRevisionDraft) -> SourceManifest:
    """升级为引用完整的内存清单；此步骤不代表文件质检通过或来源已经发布。"""
    return SourceManifest.model_validate(draft.model_dump())
