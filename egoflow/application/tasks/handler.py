"""Adapt typed application services to the scheduler's JSON boundary."""

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel

from egoflow.application.tasks.contracts import TaskCapacityView
from egoflow.application.tasks.protocols import InputPreview, TaskService
from egoflow.core.tasks import TaskControlAction
from egoflow.datasets.task_views import Pagination, TaskSummary, VersionOption


class ServiceTaskHandler[
    RequestT: BaseModel,
    DetailT: TaskSummary,
    PageT: Pagination,
    OptionT: VersionOption,
    MetadataT: Mapping[str, object],
]:
    def __init__(
        self,
        service: TaskService[RequestT, DetailT, PageT, OptionT, MetadataT],
        request_type: type[RequestT],
    ):
        self.service = service
        self.request_type = request_type

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        return dict(self.service.create(self.request_type.model_validate(payload)))

    def resume(self, task_id: str) -> dict[str, Any]:
        return dict(self.service.resume(task_id))

    def request_action(self, task_id: str, action: TaskControlAction) -> dict[str, Any]:
        return dict(self.service.request_action(task_id, action))

    def get(self, task_id: str) -> dict[str, Any]:
        return dict(self.service.get(task_id))

    def page(self, page: int = 1, page_size: int = 10) -> dict[str, Any]:
        return dict(self.service.page(page, page_size))

    def capacity(self) -> TaskCapacityView:
        return self.service.capacity()

    def options(self, input_id: str | None = None) -> list[dict[str, Any]]:
        return [dict(option) for option in self.service.version_options(input_id)]

    def preview(self, version_id: str, snapshot_id: str | None = None) -> dict[str, Any]:
        if not isinstance(self.service, InputPreview):
            raise ValueError("task type does not support input preview")
        return dict(
            self.service.preview(version_id, snapshot_id)
            if snapshot_id
            else self.service.preview(version_id)
        )

    def metadata(self) -> dict[str, Any]:
        return dict(self.service.metadata())

    def reconcile(self) -> None:
        self.service.reconcile()

    def begin_shutdown(self) -> None:
        self.service.begin_shutdown()

    def close(self) -> None:
        self.service.close()
