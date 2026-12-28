"""HTTP response contracts preserve the workbench JSON field names and types."""

from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field, StrictBool

from egoflow.core.contracts import Contract, Count, Positive
from egoflow.datasets.cleaning_task_contracts import CleaningTaskView
from egoflow.entrypoints.http.version_schemas import TaskTarget


class CleaningCapacity(Contract):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "available": True,
                    "active_task_id": None,
                    "reason": None,
                    "max_running": 1,
                }
            ]
        }
    )

    available: StrictBool
    active_task_id: UUID | None
    reason: str | None
    max_running: Positive


class CleaningTaskPage(Contract):
    tasks: list[CleaningTaskView]
    total: Count
    page: Positive
    page_size: Literal[10, 20, 50]
    capacity: CleaningCapacity


class CleaningVersionOption(Contract):
    targets: list[TaskTarget] | None = None
    id: UUID
    dataset_id: UUID
    name: str
    version_no: Positive
    publication_state: Literal["draft", "building", "published", "failed", "aborted"]
    sample_count: Count
    # SQLite EXISTS returns an integer. Keep its wire representation.
    reserved: Literal[0, 1]
    selectable: StrictBool
    disabled_reason: str | None


class CleaningVersionOptions(Contract):
    versions: list[CleaningVersionOption]


class ErrorResponse(Contract):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"error": "请求参数无效"},
                {"error": "任务不存在", "code": "TASK_NOT_FOUND"},
            ]
        }
    )

    error: str = Field(description="错误说明。")
    code: str = Field(default="", description="业务错误码，部分响应省略此字段。")
