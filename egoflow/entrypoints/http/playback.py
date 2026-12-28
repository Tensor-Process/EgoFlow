"""Short-lived seekable copies for codecs the browser cannot play directly."""

import asyncio
from collections import OrderedDict
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from fastapi.concurrency import contextmanager_in_threadpool
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from egoflow.connectors.storage.local import inspect_asset, local_path, verified_open
from egoflow.datasets.contracts import Asset
from egoflow.datasets.preview_contracts import GalleryError
from egoflow.entrypoints.http.media import media_response


async def _encode(source: BinaryIO, output: Path, request: Request) -> None:
    # Pass the verified handle to FFmpeg. A seekable input is needed for MP4s with
    # the movie index at the end. Preserve variable frame times for the overlay.
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        "/dev/stdin",
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-c:a",
        "aac",
        "-vf",
        "scale=w='min(1280,iw)':h=-2:force_divisible_by=2",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "22",
        "-threads",
        "4",
        "-pix_fmt",
        "yuv420p",
        "-vsync",
        "0",
        "-movflags",
        "+faststart",
        str(output),
    ]
    process = await asyncio.create_subprocess_exec(*args, stdin=source)
    try:
        async with asyncio.timeout(600):
            while process.returncode is None:
                if await request.is_disconnected():
                    raise GalleryError("PREVIEW_CANCELLED", "已退出视频预览")
                await asyncio.sleep(0.2)
        if process.returncode:
            raise GalleryError("PREVIEW_FAILED", "无法生成兼容视频")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


class PlaybackCache:
    """One conversion at a time per server. Release temporary files on shutdown."""

    def __init__(self, directory: Path):
        self._directory = directory
        self._videos: OrderedDict[str, Asset] = OrderedDict()
        self._lock = asyncio.Lock()

    async def response(self, video: Asset, request: Request) -> Response:
        key = video.sha256
        async with self._lock:
            # Revalidate the original even on cache hits (deleted or modified sources).
            async with contextmanager_in_threadpool(verified_open(video)) as source:
                if key not in self._videos:
                    output = self._directory / f"{key}.mp4"
                    try:
                        await _encode(source, output, request)
                        self._videos[key] = await run_in_threadpool(
                            inspect_asset, output, "video/mp4", datetime.now(UTC)
                        )
                    except OSError as exc:
                        raise GalleryError("PREVIEW_FAILED", "无法转码，请检查 FFmpeg") from exc
                    finally:
                        if key not in self._videos:
                            output.unlink(missing_ok=True)
            self._videos.move_to_end(key)
            if len(self._videos) > 4:
                _, oldest = self._videos.popitem(last=False)
                local_path(oldest.uri).unlink(missing_ok=True)
            return await run_in_threadpool(
                media_response, self._videos[key], request.headers.get("range")
            )
