"""清洗通过集合的只读传输契约；不保存像素，不访问数据库或原文件。"""

from uuid import UUID

from egoflow.core.contracts import Contract, Count, NonEmpty, Positive, Sha256
from egoflow.datasets.contracts import Asset


class CleanedBatchError(ValueError):
    """接口错误码可由 CLI/HTTP 稳定转换，不将缺失或未完成批次当作空集合。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(f"{code}: {message}")


class CleanedVideoRef(Contract):
    batch_id: UUID
    item_id: UUID
    position: Count
    relative_path: NonEmpty
    scan_id: UUID
    source_revision_id: UUID
    recording_id: UUID
    video_stream_id: UUID
    video_asset: Asset
    companion_assets: tuple[Asset, ...] = ()
    duration_us: Positive | None = None
    operator_version: NonEmpty
    scan_config_sha256: Sha256


class CleanedVideoPage(Contract):
    batch_id: UUID
    policy_version: NonEmpty
    config_sha256: Sha256
    total: Count
    items: tuple[CleanedVideoRef, ...]
    next_after_position: Count | None = None
