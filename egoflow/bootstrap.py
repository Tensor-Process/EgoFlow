"""Assemble the application runtime and coordinate its shutdown."""

from uuid import uuid4

from egoflow.application.cleaning.task_handler import CleaningTaskHandler
from egoflow.application.egocaptioner_runtime import egocaptioner_spec
from egoflow.application.egohand_runtime import egohand_spec
from egoflow.application.exports.planning import Registry
from egoflow.application.hand_annotation.task_handler import HandAnnotationTaskHandler
from egoflow.application.model_manager import ModelManager
from egoflow.application.semantic_caption.task_handler import SemanticCaptionTaskHandler
from egoflow.application.task_scheduler import TaskSchedulerManager
from egoflow.application.tasks.contracts import TaskType
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.infrastructure.exports.egodex import EgoDex
from egoflow.infrastructure.exports.lerobot import LeRobot
from egoflow.infrastructure.exports.native import Native
from egoflow.infrastructure.managed_process import ProcessSupervisor

export_formats = Registry((Native(), EgoDex(), LeRobot()))


class ApplicationRuntime:
    """Own the task scheduler, model manager and supervised child processes."""

    def __init__(self, settings: LocalStorageConfig):
        self.server_instance_id = str(uuid4())
        self.supervisor = ProcessSupervisor()
        self.models = ModelManager(
            self.server_instance_id,
            self.supervisor,
            settings.database_file.parent / "model-runtime" / self.server_instance_id,
        )
        self.tasks = TaskSchedulerManager(self.server_instance_id)
        try:
            caption_spec = egocaptioner_spec(settings)
            if caption_spec is not None:
                self.models.register(caption_spec)
            self.tasks.register(
                TaskType.SEMANTIC_CAPTION,
                SemanticCaptionTaskHandler(settings, self.models, caption_spec),
            )
            spec = egohand_spec(settings)
            if spec is not None:
                self.models.register(spec)
            self.tasks.register(
                TaskType.CLEANING,
                CleaningTaskHandler(settings, self.server_instance_id, self.supervisor),
            )
            self.tasks.register(
                TaskType.HAND_ANNOTATION,
                HandAnnotationTaskHandler(settings, self.server_instance_id, self.models, spec),
            )
            self.tasks.start()
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        self.tasks.begin_shutdown()
        try:
            self.supervisor.close()
        finally:
            try:
                self.tasks.close()
            finally:
                self.models.close()
