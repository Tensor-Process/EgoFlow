"""Adapt semantic_caption services to the shared scheduler interface."""

from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.application.semantic_caption.service import (
    CaptionTaskDetail,
    CaptionTaskPage,
    SemanticCaptionTaskService,
)
from egoflow.application.tasks.contracts import CaptionMetadata
from egoflow.application.tasks.handler import ServiceTaskHandler
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionTaskCreate
from egoflow.datasets.task_views import CaptionVersionOption
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository


class SemanticCaptionTaskHandler(
    ServiceTaskHandler[
        SemanticCaptionTaskCreate,
        CaptionTaskDetail,
        CaptionTaskPage,
        CaptionVersionOption,
        CaptionMetadata,
    ]
):
    def __init__(self, settings: LocalStorageConfig, models: ModelManager, spec: ModelSpec | None):
        self.tasks = SemanticCaptionTaskService(settings, models, spec)
        super().__init__(self.tasks, SemanticCaptionTaskCreate)

    @property
    def repository(self) -> SemanticCaptionTaskRepository:
        return self.tasks.repository

    @property
    def models(self) -> ModelManager:
        return self.tasks.models
