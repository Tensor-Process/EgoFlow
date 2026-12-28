"""双来源共用的单流读取入口；不访问数据库、不自动发布或补造缺失数据。"""

from collections.abc import Generator
from contextlib import closing

from egoflow.connectors.contracts import SourceManifest
from egoflow.connectors.errors import ReadError
from egoflow.connectors.readers.hdf5 import iter_trajectory
from egoflow.connectors.readers.video import iter_video
from egoflow.datasets.reading import DecodedVideoBatch, Selection, TrajectoryBatch

type ReadBatch = DecodedVideoBatch | TrajectoryBatch


def iter_batches(
    manifest: SourceManifest, selection: Selection
) -> Generator[ReadBatch, None, None]:
    """返回有界懒迭代器；提前终止时调用 close()（推荐 contextlib.closing）。"""
    # 合同内嵌 JSON 是浅冻结的，入口再次验证归属，不能只信调用方的类型标注。
    manifest = SourceManifest.model_validate_json(manifest.model_dump_json())
    if selection.source_revision_id != manifest.id:
        raise ReadError("REVISION_MISMATCH", str(selection.source_revision_id))
    records = {record.id: record for record in manifest.recordings}
    streams = {stream.id: stream for stream in manifest.streams}
    assets = {asset.id: asset for asset in manifest.assets}
    if selection.recording_id not in records or selection.stream_id not in streams:
        raise ReadError("SELECTION_NOT_FOUND", str(selection.stream_id))
    record, stream = records[selection.recording_id], streams[selection.stream_id]
    asset = assets[stream.asset_id]
    iterator = (
        iter_video(asset, record, stream, selection)
        if stream.modality == "rgb"
        else iter_trajectory(asset, record, stream, selection)
    )
    with closing(iterator):
        yield from iterator
