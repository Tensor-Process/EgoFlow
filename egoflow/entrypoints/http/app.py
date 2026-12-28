"""Assemble the FastAPI application without starting workers at import time."""

from collections.abc import Callable
from pathlib import Path

from fastapi import FastAPI

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.directory_picker import DirectoryPicker, create_directory_picker
from egoflow.entrypoints.http import docs
from egoflow.entrypoints.http.exceptions import install_exception_handlers
from egoflow.entrypoints.http.lifespan import workbench_lifespan
from egoflow.entrypoints.http.middleware import LocalRequestMiddleware
from egoflow.entrypoints.http.openapi import install_contract_openapi
from egoflow.entrypoints.http.routes import (
    annotations,
    cleaning,
    datasets,
    directory,
    exports,
    hand_annotation,
    model_status,
    semantic_caption,
    versioning,
)
from egoflow.entrypoints.http.static import create_static_router


def create_app(
    settings: LocalStorageConfig,
    static_root: Path,
    *,
    picker_factory: Callable[[Path], DirectoryPicker] = create_directory_picker,
) -> FastAPI:
    app = FastAPI(
        title="EgoFlow API",
        version="0.1.0a0",
        lifespan=workbench_lifespan(settings, static_root, picker_factory),
        redirect_slashes=False,
        # Serve the local read-only reference under the workbench CSP.
        docs_url=None,
        redoc_url=None,
    )
    app.add_middleware(LocalRequestMiddleware)
    install_exception_handlers(app)
    for router in (
        cleaning.router,
        hand_annotation.router,
        semantic_caption.router,
        datasets.router,
        versioning.router,
        annotations.router,
        directory.router,
        exports.router,
        model_status.router,
    ):
        app.include_router(router)
    app.include_router(docs.router)
    app.include_router(create_static_router(static_root))
    install_contract_openapi(
        app,
        cleaning.router,
        hand_annotation.router,
        semantic_caption.router,
        datasets.router,
        versioning.router,
        annotations.router,
        directory.router,
        exports.router,
        model_status.router,
    )
    return app
