"""Acquire the single-server lock and own all workbench resources."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import FastAPI

from egoflow.bootstrap import ApplicationRuntime
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.directory_browser import DirectoryBrowser
from egoflow.entrypoints.directory_picker import DirectoryPicker
from egoflow.entrypoints.http.dependencies import HttpServices
from egoflow.entrypoints.http.playback import PlaybackCache
from egoflow.infrastructure.execution_lock import execution_lock
from egoflow.infrastructure.gallery_process import GalleryWorker


def workbench_lifespan(
    settings: LocalStorageConfig,
    static_root: Path,
    picker_factory: Callable[[Path], DirectoryPicker],
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not (static_root / "index.html").is_file():
            raise RuntimeError("build frontend first: cd apps/web && npm run build")
        with (
            execution_lock(settings, resource="web-server"),
            closing(ApplicationRuntime(settings)) as runtime,
            closing(GalleryWorker(settings)) as gallery_worker,
            TemporaryDirectory(prefix="egoflow-preview-") as previews,
        ):
            picker = picker_factory(settings.project_root)
            logging.info("Directory picker selected at startup: %s", picker.backend)
            app.state.services = HttpServices(
                settings,
                runtime,
                gallery_worker,
                DirectoryBrowser(settings.project_root),
                picker,
                static_root,
                PlaybackCache(Path(previews)),
            )
            try:
                gallery_worker.ensure_running()
                yield
            finally:
                del app.state.services

    return lifespan
