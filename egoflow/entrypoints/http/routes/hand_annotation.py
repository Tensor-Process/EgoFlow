"""Version-based hand annotation API."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request

from egoflow.application.tasks.contracts import TaskCapacityView
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskCreate,
    HandAnnotationTaskError,
)
from egoflow.entrypoints.http.dependencies import Scheduler, json_body, query_parameters
from egoflow.entrypoints.http.hand_schemas import HandOptions, HandPreview, HandTask, HandTaskPage
from egoflow.entrypoints.http.parameters import EMPTY_BODY, TASK_PAGE, TaskId, json_object
from egoflow.entrypoints.http.responses import error_responses
from egoflow.entrypoints.http.schemas import CleaningCapacity

router = APIRouter(
    prefix="/api/hand-annotation-tasks",
    responses=error_responses(400, 403, 404, 409, 500, 422),
    tags=["hand annotation"],
)


@router.get(
    "",
    summary="查询手部标注任务列表",
    openapi_extra=TASK_PAGE,
    response_model=HandTaskPage,
    response_model_exclude_unset=True,
)
def list_tasks(request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """按任务序号倒序返回版本、标注进度、任务状态和执行器容量。"""
    query = query_parameters(request)
    page = scheduler.page(
        "hand_annotation", int(query.get("page", "1")), int(query.get("page_size", "10"))
    )
    return {**page, "capacity": scheduler.capacity("hand_annotation")}


@router.get(
    "/capacity",
    summary="检查手部标注执行器是否空闲",
    response_model=CleaningCapacity,
    response_model_exclude_unset=True,
)
def capacity(scheduler: Scheduler) -> TaskCapacityView:
    """检查本地执行锁和活动任务，返回能否启动新任务。"""
    return scheduler.capacity("hand_annotation")


@router.get(
    "/input-options",
    summary="列出手部标注输入版本",
    response_model=HandOptions,
    response_model_exclude_unset=True,
)
def input_options(scheduler: Scheduler) -> dict[str, Any]:
    """返回版本选项、推理后端、连接名称和部署版本，供创建表单使用。"""
    return {
        "versions": scheduler.options("hand_annotation"),
        **scheduler.metadata("hand_annotation"),
    }


@router.get(
    "/{task_id}",
    summary="查看手部标注任务详情",
    response_model=HandTask,
    response_model_exclude_unset=True,
)
def get_task(task_id: TaskId, scheduler: Scheduler) -> dict[str, Any]:
    """查询任务绑定的数据集版本、标注进度、暂停原因和可用操作。"""
    return scheduler.get("hand_annotation", task_id)


@router.post(
    "/preview",
    summary="预检相机标定",
    openapi_extra=json_object(
        "指定要检查的数据集版本。",
        version_id={"type": "string", "format": "uuid", "description": "待检查的版本 ID。"},
    ),
    response_model=HandPreview,
    response_model_exclude_unset=True,
)
def preview(request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """检查指定版本的相机标定覆盖情况，最多列出 100 个缺少有效标定的样本，不启动推理。"""
    body = json_body(request)
    if set(body) not in ({"version_id"}, {"version_id", "snapshot_id"}):
        raise HandAnnotationTaskError("HAND_REQUEST_INVALID", "请选择数据集版本")
    try:
        version_id = str(UUID(str(body["version_id"])))
    except ValueError:
        raise HandAnnotationTaskError("HAND_REQUEST_INVALID", "无效版本标识") from None
    if body.get("snapshot_id"):
        return scheduler.preview("hand_annotation", version_id, str(body["snapshot_id"]))
    return scheduler.preview("hand_annotation", version_id)


@router.post(
    "",
    status_code=202,
    summary="创建并启动手部标注任务",
    response_model=HandTask,
    response_model_exclude_unset=True,
)
def create_task(body: HandAnnotationTaskCreate, scheduler: Scheduler) -> dict[str, Any]:
    """对 version_id 对应版本的全部样本检查标定并提交推理。

    deployment_revision 指定模型部署版本。重试同一次提交时复用 idempotency_key。"""
    return scheduler.create_and_start("hand_annotation", body.model_dump(mode="json"))


def control(request: Request, scheduler: Scheduler, task_id: str, action: str) -> dict[str, Any]:
    """校验请求体为 {}，再由调度器继续、暂停或终止指定任务。"""
    if json_body(request):
        raise HandAnnotationTaskError("HAND_REQUEST_INVALID", "控制请求必须为空对象")
    if action == "resume":
        return scheduler.resume("hand_annotation", task_id)
    return scheduler.request_action("hand_annotation", task_id, action)


@router.post(
    "/{task_id}/pause",
    status_code=202,
    summary="暂停手部标注任务",
    openapi_extra=EMPTY_BODY,
    response_model=HandTask,
    response_model_exclude_unset=True,
)
def pause_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """请求在当前视频处理结束后暂停，已登记的标注结果会保留。"""
    return control(request, scheduler, task_id, "pause")


@router.post(
    "/{task_id}/resume",
    status_code=202,
    summary="继续手部标注任务",
    openapi_extra=EMPTY_BODY,
    response_model=HandTask,
    response_model_exclude_unset=True,
)
def resume_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """恢复已暂停的任务，复用已保存的结果并继续处理未完成的视频。"""
    return control(request, scheduler, task_id, "resume")


@router.post(
    "/{task_id}/terminate",
    status_code=202,
    summary="终止手部标注任务",
    openapi_extra=EMPTY_BODY,
    response_model=HandTask,
    response_model_exclude_unset=True,
)
def terminate_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """请求在当前视频处理结束后终止任务，保留已经保存的标注结果。"""
    return control(request, scheduler, task_id, "terminate")
