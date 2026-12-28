"""Local dataset ingestion and recoverable CPU thumbnail work; no GPU calls."""

import json
import logging
from collections.abc import Callable, Generator
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryFile
from typing import Any

from sqlalchemy import text

from egoflow.application.gallery.egodex import ensure_native
from egoflow.connectors.contracts import EgoDexSpec, RawVideoSpec, SourceManifest
from egoflow.connectors.sources.local import ADAPTER_VERSION, inspect_source, validate_source
from egoflow.connectors.storage.local import (
    VIDEO_MEDIA_TYPES,
    local_path,
)
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.catalog import SourceCatalog
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.datasets.previews import VideoPreviews
from egoflow.infrastructure.execution_lock import execution_lock
from egoflow.persistence.gallery import rows

LOG = logging.getLogger(__name__)


def _egodex_pairs(root: Path) -> list[Path]:
    videos = []
    for path in sorted(root.rglob("*")):
        if path.suffix not in {".mp4", ".hdf5"} or path.is_dir():
            continue
        relative = path.relative_to(root)
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise GalleryError("OUTSIDE_SOURCE", f"{relative} 无法读取或指向所选目录之外")
        other = path.with_suffix(".hdf5" if path.suffix == ".mp4" else ".mp4")
        if not other.is_file():
            raise GalleryError("INVALID_EGODEX", f"{relative} 缺少同名配对文件 {other.name}")
        if path.suffix == ".mp4":
            if path.resolve().with_suffix(".hdf5") != other:
                raise GalleryError("INVALID_EGODEX", f"{relative} 的链接目标与配对文件不一致")
            videos.append(path)
    if not videos:
        raise GalleryError("INVALID_EGODEX", "所选目录没有同名配对的 .mp4 和 .hdf5 文件")
    return videos


class DatasetGallery(VideoPreviews):
    def __init__(
        self, settings: LocalStorageConfig, *, stop_requested: Callable[[], bool] | None = None
    ):
        super().__init__(settings)
        self.stop_requested = stop_requested or (lambda: False)

    def _inspect_egodex(self, path: Path, root: Path) -> SourceManifest:
        uri = path.as_uri()
        # Preserve the declared split and options of an already published source.
        with self.repository.engine.connect() as c:
            previous = rows(
                c,
                """SELECT v.spec_json FROM source_revisions v
                JOIN sources s ON s.id=v.source_id WHERE s.origin_uri=:uri
                AND s.adapter_name='egodex' AND v.status='published'
                ORDER BY v.revision_no DESC LIMIT 1""",
                uri=uri,
            )
        spec = (
            EgoDexSpec.model_validate(json.loads(previous[0]["spec_json"]))
            if previous
            else EgoDexSpec(uri=uri, adapter_version=ADAPTER_VERSION)
        )
        draft = inspect_source(spec, strict_egodex=True)
        for issue in draft.issues:
            if issue.severity != "error":
                continue
            relative = path.relative_to(root)
            if issue.code.startswith(("HDF5_", "EGODEX_")):
                relative = relative.with_suffix(".hdf5")
            detail = issue.message.removeprefix(f"{path}: {issue.code}: ")
            if issue.code == "HDF5_PROBE_FAILED":
                detail = "无法读取 HDF5 文件，请检查文件是否损坏"
            elif issue.code == "VIDEO_DECODE_FAILED":
                detail = "无法解码 MP4 视频"
            elif issue.code == "HDF5_SHAPE_UNSUPPORTED" and detail == "/camera/intrinsic":
                detail = "/camera/intrinsic 应为 3×3 数值矩阵"
            elif not issue.code.startswith("EGODEX_"):
                detail = f"{issue.code} · {detail}"
            raise GalleryError(issue.code, f"{relative} · {detail}")
        return validate_source(draft)

    def _checked_egodex(
        self, version_id: str, root: Path, videos: list[Path]
    ) -> Generator[SourceManifest]:
        # Stage only validated manifests. This bounds memory and avoids a second video decode.
        self.repository.progress(
            version_id, stage="checking", total_count=len(videos), completed_count=0
        )
        with TemporaryFile(mode="w+t", encoding="utf-8") as staged:
            for position, path in enumerate(videos):
                if self.stop_requested():
                    raise KeyboardInterrupt
                manifest = self._inspect_egodex(path, root)
                staged.write(manifest.model_dump_json() + "\n")
                self.repository.progress(version_id, completed_count=position + 1)
            self.repository.progress(version_id, stage="importing", completed_count=0)
            staged.seek(0)
            for line in staged:
                yield SourceManifest.model_validate_json(line)

    def import_directory(self, version: dict[str, Any]) -> None:
        """Retrying an interrupted import reuses sources and published thumbnails."""
        members: list[dict[str, Any]] = []
        with self.repository.engine.connect() as c:
            format_type: str = c.execute(
                text("SELECT format_type FROM datasets WHERE id=:id"), {"id": version["dataset_id"]}
            ).scalar_one()
        raw = format_type == "raw_video"
        try:
            root = local_path(version["directory_uri"]).resolve(strict=True)
            if not root.is_dir():
                raise GalleryError("INVALID_SOURCE", "请选择数据集文件夹")
            if raw:
                videos = sorted(
                    p
                    for p in root.rglob("*")
                    if p.is_file() and p.suffix.lower() in VIDEO_MEDIA_TYPES
                )
                if not videos:
                    raise GalleryError("NO_VIDEO", "文件夹内没有支持的视频文件")
                if any(not p.resolve(strict=True).is_relative_to(root) for p in videos):
                    raise GalleryError("OUTSIDE_SOURCE", "视频链接不能指向所选文件夹之外")
                self.repository.progress(
                    version["id"], total_count=len(videos), stage="importing", completed_count=0
                )
                manifests = (
                    validate_source(
                        inspect_source(
                            RawVideoSpec(
                                uri=path.resolve(strict=True).as_uri(),
                                adapter_version=ADAPTER_VERSION,
                            )
                        )
                    )
                    for path in videos
                )
            else:
                videos = _egodex_pairs(root)
                manifests = self._checked_egodex(version["id"], root, videos)
            with closing(SourceCatalog(self.settings)) as catalog, closing(manifests):
                for position, (path, inspected) in enumerate(zip(videos, manifests, strict=True)):
                    if self.stop_requested():
                        raise KeyboardInterrupt
                    published = catalog.publish(inspected, actor="local:dataset-import")
                    manifest = published.manifest
                    record = manifest.recordings[0]
                    stream = next(s for s in manifest.streams if s.modality == "rgb")
                    self.ensure_original(str(stream.id))
                    if not raw:
                        ensure_native(self.settings, self.repository, str(stream.id))
                    members.append(
                        {
                            "revision": str(manifest.id),
                            "recording": str(record.id),
                            "stream": str(stream.id),
                            "name": path.relative_to(root).with_suffix("").as_posix(),
                        }
                    )
                    self.repository.progress(version["id"], completed_count=position + 1)
            self.repository.publish(version["id"], members)
        except Exception as exc:
            LOG.exception("dataset import failed: %s", version["id"])
            self.repository.progress(
                version["id"],
                import_status="failed",
                stage="failed",
                error_code=getattr(exc, "code", "INVALID_RAW_VIDEO" if raw else "INVALID_EGODEX"),
                error_detail=(
                    str(exc)
                    if isinstance(exc, GalleryError)
                    else "无法读取原始视频，请检查所选文件夹及视频文件。"
                    if raw
                    else "EgoDex 导入失败，请检查文件权限或服务日志。"
                ),
            )

    def backfill_egodex(self, version_id: str) -> int:
        """Add missing native data to previously published streams without editing membership."""
        with self.repository.engine.connect() as c:
            pending = rows(
                c,
                """SELECT DISTINCT i.video_stream_id FROM dataset_version_items i
                JOIN dataset_versions v ON v.id=i.dataset_version_id
                JOIN datasets d ON d.id=v.dataset_id
                JOIN source_revisions r ON r.id=i.source_revision_id
                JOIN sources s ON s.id=r.source_id
                WHERE v.id=:id AND v.publication_state='published' AND d.deleted_at IS NULL
                AND d.format_type='egodex' AND s.adapter_name='egodex' AND NOT EXISTS
                (SELECT 1 FROM egodex_annotations n WHERE n.video_stream_id=i.video_stream_id)""",
                id=version_id,
            )
        for item in pending:
            ensure_native(self.settings, self.repository, item["video_stream_id"])
        return len(pending)

    def work_once(self) -> bool:
        with execution_lock(self.settings, resource="gallery"):
            with self.repository.engine.begin() as c:
                c.execute(
                    text(
                        "UPDATE video_thumbnail_renders SET status='pending' WHERE status='running'"
                    )
                )
                imports = rows(
                    c,
                    "SELECT * FROM dataset_versions WHERE origin_kind='import' AND "
                    "import_status='importing' "
                    "ORDER BY created_at LIMIT 1",
                )
            if imports:
                self.import_directory(imports[0])
            with self.repository.engine.connect() as c:
                normals = rows(
                    c,
                    """SELECT n.id FROM hand_pose_normalizations n
                    JOIN hand_pose_annotations a ON a.id=n.annotation_id
                    LEFT JOIN video_preview_bindings p ON p.video_stream_id=a.video_stream_id
                    LEFT JOIN hand_pose_normalizations old ON old.id=p.active_hand_normalization_id
                    WHERE a.status='succeeded' AND (old.id IS NULL OR
                      n.created_at>old.created_at OR (n.created_at=old.created_at AND n.id>old.id)
                      OR (EXISTS (SELECT 1 FROM hand_annotation_task_inputs ti
                          WHERE ti.normalization_id=n.id) AND NOT EXISTS (
                          SELECT 1 FROM video_thumbnail_renders r
                          WHERE r.hand_normalization_id=n.id)))
                    ORDER BY n.created_at,n.id LIMIT 32""",
                )
            for normal in normals:
                try:
                    self.activate_hand(normal["id"]) or self.ensure_hand_preview(normal["id"])
                except Exception:
                    LOG.exception("cannot enqueue hand preview %s", normal["id"])
            with self.repository.engine.connect() as c:
                pending = rows(
                    c,
                    "SELECT id FROM video_thumbnail_renders WHERE status='pending' "
                    "ORDER BY created_at,id LIMIT 32",
                )
            for item in pending:
                try:
                    self.render(item["id"])
                except Exception:
                    LOG.exception("cannot render preview %s", item["id"])
            return bool(imports or normals or pending)
