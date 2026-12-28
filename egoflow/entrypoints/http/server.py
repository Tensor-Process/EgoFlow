"""Run one loopback Uvicorn process for the server-owned task scheduler."""

import socket
from collections.abc import Callable
from pathlib import Path

import uvicorn

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.directory_picker import DirectoryPicker, create_directory_picker
from egoflow.entrypoints.http.app import create_app


class WorkbenchServer(uvicorn.Server):
    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        await super().startup(sockets=sockets)
        if self.started and sockets:
            port = sockets[0].getsockname()[1]
            print(f"EgoFlow: http://127.0.0.1:{port}", flush=True)


def serve(
    settings: LocalStorageConfig,
    port: int,
    *,
    static_root: Path,
    picker_factory: Callable[[Path], DirectoryPicker] = create_directory_picker,
) -> None:
    app = create_app(settings, static_root, picker_factory=picker_factory)
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        workers=1,
        access_log=False,
        log_level="warning",
        proxy_headers=False,
        timeout_graceful_shutdown=5,
    )
    # An explicitly bound socket preserves port=0 for embedded callers and tests.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind(("127.0.0.1", port))
        WorkbenchServer(config).run(sockets=[listener])
