"""Verified media reads with bounded, single-range video streaming."""

import re
from collections.abc import Iterator
from contextlib import ExitStack

from starlette.background import BackgroundTask
from starlette.responses import Response, StreamingResponse

from egoflow.connectors.errors import ReadError
from egoflow.connectors.storage.local import verified_open
from egoflow.datasets.contracts import Asset
from egoflow.entrypoints.http.exceptions import error_json


def thumbnail_response(asset: Asset) -> Response:
    try:
        with verified_open(asset) as source:
            return Response(source.read(), media_type="image/jpeg")
    except (ReadError, OSError):
        return error_json(410, {"error": "缩略图暂不可用"})


def media_response(asset: Asset, requested: str | None) -> Response:
    resources = ExitStack()
    try:
        # Verify before sending headers and retain this handle through the stream.
        source = resources.enter_context(verified_open(asset))
        size = asset.size_bytes
        start, end = 0, size - 1
        if requested:
            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
            if not match or not any(match.groups()):
                resources.close()
                return error_json(416, {"error": "invalid media range"})
            first, last = match.groups()
            start = int(first) if first else max(0, size - int(last))
            end = min(int(last), size - 1) if first and last else size - 1
            if start > end or start >= size:
                resources.close()
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        source.seek(start)

        def chunks() -> Iterator[bytes]:
            with resources:
                remaining = end - start + 1
                while remaining:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        headers = {
            "Content-Length": str(end - start + 1),
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-cache",
        }
        if requested:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return StreamingResponse(
            chunks(),
            status_code=206 if requested else 200,
            media_type=asset.media_type,
            headers=headers,
            background=BackgroundTask(resources.close),
        )
    except BaseException:
        resources.close()
        raise
