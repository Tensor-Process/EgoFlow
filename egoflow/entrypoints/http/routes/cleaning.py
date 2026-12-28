"""Version-based cleaning API."""

from typing import Any

from fastapi import APIRouter, Request

from egoflow.application.tasks.contracts import TaskCapacityView
from egoflow.datasets.cleaning_task_contracts import CleaningTaskCreate, CleaningTaskView
from egoflow.entrypoints.http.dependencies import Scheduler, json_body, query_parameters
from egoflow.entrypoints.http.parameters import EMPTY_BODY, TASK_PAGE, TaskId, query
from egoflow.entrypoints.http.schemas import (
    CleaningCapacity,
    CleaningTaskPage,
    CleaningVersionOptions,
    ErrorResponse,
)

router = APIRouter(
    prefix="/api/cleaning-tasks",
    tags=["cleaning"],
    responses={
        status: {"model": ErrorResponse, "description": description}
        for status, description in {
            400: "参数或请求体无效",
            403: "需要本机 Host，POST 还需要同源 Origin",
            404: "任务或输入版本不存在",
            409: "状态冲突、重复提交冲突或执行器忙碌",
            500: "服务内部错误",
        }.items()
    },
)


@router.get(
    "", summary="查询清洗任务列表", openapi_extra=TASK_PAGE, response_model=CleaningTaskPage
)
def list_tasks(request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """按任务序号倒序返回清洗进度、输入输出版本和执行器是否空闲。"""
    capacity = scheduler.capacity("cleaning")
    query = query_parameters(request)
    page = scheduler.page(
        "cleaning", int(query.get("page", "1")), int(query.get("page_size", "10"))
    )
    return {**page, "capacity": capacity}


@router.get("/capacity", summary="检查清洗执行器是否空闲", response_model=CleaningCapacity)
def capacity(scheduler: Scheduler) -> TaskCapacityView:
    """核对执行锁，识别已中断的任务，返回当前占用任务及无法启动的原因。"""
    return scheduler.capacity("cleaning")


@router.get(
    "/input-options",
    summary="列出清洗输入版本",
    response_model=CleaningVersionOptions,
    response_model_exclude_unset=True,
)
def input_options(scheduler: Scheduler) -> dict[str, Any]:
    """列出数据集版本及不可选原因。清洗要求输入版本已发布且含有样本。"""
    scheduler.capacity("cleaning")
    return {"versions": scheduler.options("cleaning")}


@router.get(
    "/output-options",
    summary="列出清洗输出版本",
    response_model=CleaningVersionOptions,
    response_model_exclude_unset=True,
    openapi_extra={
        "parameters": [
            query(
                "input_version_id",
                "清洗前的数据集版本 ID。",
                required=True,
                type="string",
                format="uuid",
            )
        ]
    },
)
def output_options(request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """根据输入版本查找同一数据集中可写入的空白草稿，标明不可选原因。"""
    scheduler.capacity("cleaning")
    input_id = query_parameters(request).get("input_version_id")
    if not input_id:
        raise ValueError("input_version_id is required")
    return {"versions": scheduler.options("cleaning", input_id)}


@router.get("/{task_id}", summary="查看清洗任务详情", response_model=CleaningTaskView)
def get_task(task_id: TaskId, scheduler: Scheduler) -> dict[str, Any]:
    """返回通过、排除、失败和待处理的样本数，以及当前阶段、错误和可用操作。"""
    scheduler.capacity("cleaning")
    return scheduler.get("cleaning", task_id)


@router.post("", status_code=202, summary="创建并启动清洗任务", response_model=CleaningTaskView)
def create_task(body: CleaningTaskCreate, scheduler: Scheduler) -> dict[str, Any]:
    """固定 input_version_id 的样本，清洗完成后将通过的样本发布到输出版本。

    output.mode 选 new 时新建版本，选 existing 时还要传入空白草稿的 output.version_id。
    重试同一次提交时复用 idempotency_key，返回 202 后可按任务 ID 查询进度。"""
    return scheduler.create_and_start("cleaning", body.model_dump(mode="json"))


def control(request: Request, scheduler: Scheduler, task_id: str, action: str) -> dict[str, Any]:
    """校验请求体为 {}，再由调度器继续、暂停或终止指定任务。"""
    if json_body(request):
        raise ValueError("task control body must be empty")
    if action == "resume":
        return scheduler.resume("cleaning", task_id)
    return scheduler.request_action("cleaning", task_id, action)


@router.post(
    "/{task_id}/pause",
    status_code=202,
    summary="暂停清洗任务",
    openapi_extra=EMPTY_BODY,
    response_model=CleaningTaskView,
)
def pause_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """请求在当前样本处理结束后暂停，保留已经完成的清洗判定。"""
    return control(request, scheduler, task_id, "pause")


@router.post(
    "/{task_id}/resume",
    status_code=202,
    summary="继续清洗任务",
    openapi_extra=EMPTY_BODY,
    response_model=CleaningTaskView,
)
def resume_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """从暂停的任务恢复执行，保留已有判定并重试尚未成功处理的样本。"""
    return control(request, scheduler, task_id, "resume")


@router.post(
    "/{task_id}/terminate",
    status_code=202,
    summary="终止清洗任务",
    openapi_extra=EMPTY_BODY,
    response_model=CleaningTaskView,
)
def terminate_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """请求在样本边界结束清洗，终止后不发布输出版本，任务不能继续。"""
    return control(request, scheduler, task_id, "terminate")
