"""Explicit per-server dependencies shared by the business routers."""

from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, cast
from urllib.parse import parse_qs

from fastapi import Depends, Request

from egoflow.application.model_manager import ModelManager
from egoflow.application.task_scheduler import TaskSchedulerManager
from egoflow.bootstrap import ApplicationRuntime
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.directory_browser import DirectoryBrowser
from egoflow.entrypoints.directory_picker import DirectoryPicker
from egoflow.entrypoints.http.playback import PlaybackCache
from egoflow.infrastructure.gallery_process import GalleryWorker
from egoflow.persistence.gallery import GalleryRepository
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository


@dataclass(frozen=True)
class HttpServices:
    settings: LocalStorageConfig
    runtime: ApplicationRuntime
    gallery_worker: GalleryWorker
    directory_browser: DirectoryBrowser
    directory_picker: DirectoryPicker
    static_root: Path
    playback: PlaybackCache


def get_services(request: Request) -> HttpServices:
    return cast(HttpServices, request.app.state.services)


Services = Annotated[HttpServices, Depends(get_services)]


def get_scheduler(services: Services) -> TaskSchedulerManager:
    return services.runtime.tasks


def get_models(services: Services) -> ModelManager:
    return services.runtime.models


Scheduler = Annotated[TaskSchedulerManager, Depends(get_scheduler)]
Models = Annotated[ModelManager, Depends(get_models)]


def get_gallery(services: Services) -> Iterator[GalleryRepository]:
    with closing(GalleryRepository(services.settings)) as repository:
        yield repository


def get_captions(services: Services) -> Iterator[SemanticCaptionTaskRepository]:
    with closing(SemanticCaptionTaskRepository(services.settings)) as repository:
        yield repository


Gallery = Annotated[GalleryRepository, Depends(get_gallery)]
Captions = Annotated[SemanticCaptionTaskRepository, Depends(get_captions)]


def query_parameters(request: Request) -> dict[str, str]:
    # Existing clients use the first nonempty value when a key is repeated.
    return {key: values[0] for key, values in parse_qs(request.url.query).items()}


def json_body(request: Request) -> dict[str, Any]:
    return cast(dict[str, Any], request.state.json_body)
