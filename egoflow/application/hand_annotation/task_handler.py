"""Adapt hand_annotation services to the shared scheduler interface."""

from egoflow.application.hand_annotation.service import HandAnnotationTaskService
from egoflow.application.model_manager import ModelManager, ModelSpec
from egoflow.application.tasks.contracts import HandMetadata
from egoflow.application.tasks.handler import ServiceTaskHandler
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.hand_annotation_task_contracts import HandAnnotationTaskCreate
from egoflow.datasets.task_views import HandTaskResult, TaskPage, VersionOption


class HandAnnotationTaskHandler(
    ServiceTaskHandler[
        HandAnnotationTaskCreate,
        HandTaskResult,
        TaskPage[HandTaskResult],
        VersionOption,
        HandMetadata,
    ]
):
    def __init__(
        self,
        settings: LocalStorageConfig,
        server_id: str,
        models: ModelManager,
        spec: ModelSpec | None,
    ):
        self.tasks = HandAnnotationTaskService(
            settings, server_instance_id=server_id, models=models, spec=spec
        )
        super().__init__(self.tasks, HandAnnotationTaskCreate)
