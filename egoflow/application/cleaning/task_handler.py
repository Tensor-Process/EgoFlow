"""Adapt cleaning services to the shared scheduler interface."""

from egoflow.application.cleaning.service import CleaningTaskService
from egoflow.application.tasks.contracts import CleaningMetadata
from egoflow.application.tasks.handler import ServiceTaskHandler
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.cleaning_task_contracts import CleaningTaskCreate
from egoflow.datasets.task_views import CleaningTaskResult, CleaningVersionOption, TaskPage
from egoflow.infrastructure.managed_process import ProcessSupervisor


class CleaningTaskHandler(
    ServiceTaskHandler[
        CleaningTaskCreate,
        CleaningTaskResult,
        TaskPage[CleaningTaskResult],
        CleaningVersionOption,
        CleaningMetadata,
    ]
):
    def __init__(
        self, settings: LocalStorageConfig, server_instance_id: str, supervisor: ProcessSupervisor
    ):
        self.tasks = CleaningTaskService(
            settings, server_instance_id=server_instance_id, supervisor=supervisor
        )
        super().__init__(self.tasks, CleaningTaskCreate)
