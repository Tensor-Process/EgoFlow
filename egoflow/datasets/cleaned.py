"""已完成清洗批次的统一读取；batch_id 是固定数据入口，不自动选择最新批次。"""

from collections.abc import Generator
from contextlib import closing
from uuid import UUID

from egoflow.connectors.contracts import SourceManifest
from egoflow.connectors.reading import iter_batches
from egoflow.core.contracts import TimeRange
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.catalog import SourceCatalog
from egoflow.datasets.cleaned_contracts import CleanedBatchError, CleanedVideoPage
from egoflow.datasets.reading import DecodedVideoBatch, Selection, validate_selection
from egoflow.persistence.cleaning import CleaningRepository


class CleanedBatchReader:
    """list_items 只查 SQL；iter_video 返回有界懒迭代器，文件在迭代时验证身份。

    调用方负责 close；提前结束迭代时对迭代器使用 closing。视频检查通过不代表
    HDF5 的轨迹/标签已验收，这里只保留其来源资产引用。
    """

    def __init__(self, settings: LocalStorageConfig):
        self.repository = CleaningRepository(settings)
        self.catalog = SourceCatalog(settings)

    def close(self) -> None:
        self.repository.close()
        self.catalog.close()

    def list_items(
        self, batch_id: UUID | str, *, after_position: int = -1, limit: int = 100
    ) -> CleanedVideoPage:
        return self.repository.accepted_page(
            str(batch_id), after_position=after_position, limit=limit
        )

    def iter_video(
        self,
        batch_id: UUID | str,
        item_id: UUID | str,
        *,
        interval: TimeRange | None = None,
        max_samples: int = 8,
        max_bytes: int = 64 * 1024 * 1024,
    ) -> Generator[DecodedVideoBatch, None, None]:
        ref = self.repository.accepted_item(str(batch_id), str(item_id))
        manifest = self.catalog.get(ref.source_revision_id).manifest
        record = next((r for r in manifest.recordings if r.id == ref.recording_id), None)
        stream = next((s for s in manifest.streams if s.id == ref.video_stream_id), None)
        asset = next((a for a in manifest.assets if a.id == ref.video_asset.id), None)
        if (
            record is None
            or stream is None
            or asset != ref.video_asset
            or any(a not in manifest.assets for a in ref.companion_assets)
        ):
            raise CleanedBatchError(
                "INVALID_CLEANED_BATCH", "published source differs from reference"
            )
        selection = Selection(
            source_revision_id=ref.source_revision_id,
            recording_id=ref.recording_id,
            stream_id=ref.video_stream_id,
            interval=interval,
            max_samples=max_samples,
            max_bytes=max_bytes,
        )
        validate_selection(selection, record, stream)
        return self._batches(manifest, selection)

    @staticmethod
    def _batches(
        manifest: SourceManifest, selection: Selection
    ) -> Generator[DecodedVideoBatch, None, None]:
        with closing(iter_batches(manifest, selection)) as batches:
            for batch in batches:
                if not isinstance(batch, DecodedVideoBatch):
                    raise CleanedBatchError("INVALID_CLEANED_BATCH", "expected RGB video batch")
                yield batch
