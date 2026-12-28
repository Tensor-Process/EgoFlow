"""只读本地存储：发现、计算内容身份，并在读取前验证同一文件句柄。"""

import hashlib
import os
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from threading import Lock
from typing import BinaryIO
from urllib.parse import unquote, urlsplit
from uuid import NAMESPACE_URL, uuid5

from egoflow.connectors.errors import ReadError
from egoflow.core.contracts import FileUri
from egoflow.datasets.contracts import Asset

VIDEO_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".webm": "video/webm",
}


def local_path(uri: FileUri) -> Path:
    """将契约中的绝对本地 URI 转为路径，不接受远程主机或相对路径。"""
    parsed = urlsplit(uri)
    if (
        parsed.scheme != "file"
        or parsed.netloc not in ("", "localhost")
        or parsed.query
        or parsed.fragment
        or not unquote(parsed.path).startswith("/")
    ):
        raise ReadError("INVALID_URI", uri)
    return Path(unquote(parsed.path))


type FileStamp = tuple[int, int, int, int, int]


def _stamp(handle: BinaryIO) -> FileStamp:
    stat = os.fstat(handle.fileno())
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


# Opt-in for repeated frame reads on local POSIX files. Never retain open handles.
# ctime catches a same-size in-place edit even if mtime was restored.
_verified: OrderedDict[FileStamp, str] = OrderedDict()
_lock = Lock()


def _matches(handle: BinaryIO, stamp: FileStamp, digest: str, reuse: bool) -> bool:
    if not reuse or os.name != "posix":
        return _digest(handle) == digest
    with _lock:
        if _verified.get(stamp) == digest:
            _verified.move_to_end(stamp)
            return True
    if _digest(handle) != digest or _stamp(handle) != stamp:
        return False
    with _lock:
        _verified[stamp] = digest
        if len(_verified) > 4096:
            _verified.popitem(last=False)
    return True


def _digest(handle: BinaryIO) -> str:
    """分块哈希，内存开销不随文件大小增长。调用方负责 rewind。"""
    digest = hashlib.sha256()
    while block := handle.read(1024 * 1024):
        digest.update(block)
    return digest.hexdigest()


def inspect_asset(path: Path, media_type: str, created_at: datetime) -> Asset:
    """读取实际文件而非仅相信目录项；不复制、不接管来源资产。"""
    path = path.resolve(strict=True)
    with path.open("rb") as handle:
        before = _stamp(handle)
        digest = _digest(handle)
        if _stamp(handle) != before:
            raise ReadError("ASSET_CHANGED", str(path))
    return Asset(
        id=uuid5(NAMESPACE_URL, f"{path.as_uri()}#{digest}"),
        created_at=created_at,
        uri=path.as_uri(),
        media_type=media_type,
        sha256=digest,
        size_bytes=before[2],
    )


@contextmanager
def verified_open(asset: Asset, *, reuse: bool = False) -> Iterator[BinaryIO]:
    """哈希验证后交出原句柄，避免验证与重新按路径打开之间发生文件替换。"""
    path = local_path(asset.uri)
    try:
        handle = path.open("rb")
    except OSError as exc:
        raise ReadError("ASSET_UNREADABLE", f"{path}: {exc}") from exc
    with handle:
        before = _stamp(handle)
        if before[2] != asset.size_bytes or not _matches(handle, before, asset.sha256, reuse):
            raise ReadError("ASSET_CHANGED", str(path))
        if _stamp(handle) != before:
            raise ReadError("ASSET_CHANGED", str(path))
        handle.seek(0)
        try:
            yield handle
        finally:
            if not handle.closed and _stamp(handle) != before:
                raise ReadError("ASSET_CHANGED", str(path))


def discover_videos(
    uri: FileUri,
    patterns: tuple[str, ...] = ("*.mp4",),
    *,
    recursive: bool = False,
    suffixes: tuple[str, ...] = (".mp4",),
) -> tuple[Path, ...]:
    """稳定排序；单文件 URI 可用于精确选择一个 EgoDex 配对，目录不静默截断。"""
    root = local_path(uri).resolve(strict=True)
    if root.is_file():
        if root.suffix.lower() not in suffixes:
            raise ReadError("UNSUPPORTED_SOURCE", str(root))
        return (root,)
    found: set[Path] = set()
    for pattern in patterns:
        if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
            raise ReadError("INVALID_PATTERN", pattern)
        for path in root.rglob(pattern) if recursive else root.glob(pattern):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root):
                raise ReadError("OUTSIDE_SOURCE", str(path))
            found.add(resolved)
    if not found:
        raise ReadError("NO_VIDEO", str(root))
    return tuple(sorted(found))
