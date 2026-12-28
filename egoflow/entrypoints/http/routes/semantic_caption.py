"""Managed caption tasks and their persisted clip results."""

from typing import Any

from fastapi import APIRouter, Request
from starlette.responses import Response

from egoflow.application.tasks.contracts import TaskCapacityView
from egoflow.datasets import task_views
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionTaskCreate
from egoflow.entrypoints.http.caption_schemas import (
    CaptionCapacity,
    CaptionClipPage,
    CaptionOptions,
    CaptionResults,
    CaptionTask,
    CaptionTaskPage,
)
from egoflow.entrypoints.http.dependencies import Captions, Scheduler, json_body, query_parameters
from egoflow.entrypoints.http.media import media_response
from egoflow.entrypoints.http.parameters import (
    EMPTY_BODY,
    MEDIA_RANGE,
    ClipId,
    TaskId,
    offsets,
    pagination,
)
from egoflow.entrypoints.http.responses import error_responses, media_responses

router = APIRouter(
    prefix="/api/semantic-caption-tasks",
    responses=error_responses(400, 403, 404, 409, 500),
    tags=["semantic caption"],
)


@router.get(
    "",
    summary="查询语义标注任务列表",
    openapi_extra=pagination(10, maximum=100, minimum=1),
    response_model=CaptionTaskPage,
    response_model_exclude_unset=True,
)
def list_tasks(request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """按创建时间倒序返回任务进度、输入输出信息和执行器容量。"""
    query = query_parameters(request)
    return scheduler.page(
        "semantic_annotation", int(query.get("page", "1")), int(query.get("page_size", "10"))
    )


@router.get(
    "/capacity",
    summary="检查语义标注执行器是否空闲",
    response_model=CaptionCapacity,
    response_model_exclude_unset=True,
)
def capacity(scheduler: Scheduler) -> TaskCapacityView:
    """返回模型版本、当前任务和不可用原因。模型未配置时无法启动任务。"""
    return scheduler.capacity("semantic_annotation")


@router.get(
    "/input-options",
    summary="列出语义标注输入选项",
    response_model=CaptionOptions,
    response_model_exclude_unset=True,
)
def input_options(scheduler: Scheduler) -> dict[str, Any]:
    """返回可选数据集版本、预计输出版本号、支持的语言和模型状态。"""
    return {
        "versions": scheduler.options("semantic_annotation"),
        **scheduler.capacity("semantic_annotation"),
        **scheduler.metadata("semantic_annotation"),
    }


@router.get(
    "/{task_id}/clips",
    summary="分页查看已生成的切片",
    openapi_extra=pagination(12, maximum=50, minimum=1),
    response_model=CaptionClipPage,
    response_model_exclude_unset=True,
)
def clips(
    task_id: TaskId, request: Request, captions: Captions
) -> task_views.ItemPage[task_views.CaptionClip]:
    """按样本名返回切片时长、语义描述、复核标记和媒体链接，任务执行中也可查看。"""
    query = query_parameters(request)
    return captions.clips(task_id, int(query.get("page", "1")), int(query.get("page_size", "12")))


@router.get(
    "/{task_id}/clips/{clip_id}/video",
    summary="播放语义切片",
    openapi_extra=MEDIA_RANGE,
    response_class=Response,
    responses=media_responses("video/mp4", ranges=True),
)
def video(task_id: TaskId, clip_id: ClipId, request: Request, captions: Captions) -> Response:
    """读取指定任务下切片的 MP4 视频。有效的单段 Range 请求返回 206，范围无效返回 416。"""
    return media_response(captions.clip_asset(task_id, clip_id), request.headers.get("range"))


@router.get(
    "/{task_id}/clips/{clip_id}/thumbnail",
    summary="读取语义切片缩略图",
    openapi_extra=MEDIA_RANGE,
    response_class=Response,
    responses=media_responses("image/jpeg", ranges=True),
)
def thumbnail(task_id: TaskId, clip_id: ClipId, request: Request, captions: Captions) -> Response:
    """按任务和切片 ID 读取已生成的 JPEG 缩略图，支持单段字节范围请求。"""
    return media_response(captions.clip_asset(task_id, clip_id, True), request.headers.get("range"))


@router.get(
    "/{task_id}/results",
    summary="分页查询推理窗口结果",
    openapi_extra=offsets(100),
    response_model=CaptionResults,
    response_model_exclude_unset=True,
)
def results(task_id: TaskId, request: Request, captions: Captions) -> task_views.CaptionResults:
    """按窗口顺序读取保存的输入、来源和解析结果。时间相对视频首个有效时间戳，尚未跨窗口合并。"""
    query = query_parameters(request)
    return captions.results(task_id, int(query.get("offset", "0")), int(query.get("limit", "100")))


@router.get(
    "/{task_id}",
    summary="查看语义标注任务详情",
    response_model=CaptionTask,
    response_model_exclude_unset=True,
)
def get_task(task_id: TaskId, scheduler: Scheduler) -> dict[str, Any]:
    """查询任务配置、进度和错误。数据集版本任务按原始样本统计，批次任务按推理窗口统计。"""
    return scheduler.get("semantic_annotation", task_id)


@router.post(
    "",
    status_code=202,
    summary="创建并启动语义标注任务",
    response_model=CaptionTask,
    response_model_exclude_unset=True,
)
def create_task(body: SemanticCaptionTaskCreate, scheduler: Scheduler) -> dict[str, Any]:
    """input_version_id 和 batch_id 必须二选一。快照任务处理全部样本。
    指定 target 后，full 配合 layers=["segments", "semantic"] 同时标注任务指令和动作。
    overview 仅生成 Episode 任务指令，segments 仅拆解并标注整段视频的动作。
    兼容旧请求，未选择标注层的 full 默认只更新动作。三种任务均可独立选择输出语言。
    显式 legacy_clips 或旧版无目标请求沿用切片。
    批次任务可以用 item_ids 或 limit 选择通过清洗的视频。

    model_revision 取自输入选项。language 默认 en，中文为 zh-CN。overlap_us 以微秒计。
    sampling 控制抽帧频率和每个窗口的帧数上限，max_frames 须为偶数。快照任务的任务指令
    会在帧数上限内均匀采样，实际采样频率记录在对应窗口中。
    generation 控制生成长度、温度和随机种子。重试同一次提交时复用 idempotency_key。
    """
    return scheduler.create_and_start(
        "semantic_annotation", body.model_dump(mode="json", exclude_unset=True)
    )


def control(request: Request, scheduler: Scheduler, task_id: str, action: str) -> dict[str, Any]:
    """校验请求体为 {}，再由调度器继续、暂停或终止指定任务。"""
    if json_body(request):
        raise ValueError("task controls require an empty JSON object")
    if action == "resume":
        return scheduler.resume("semantic_annotation", task_id)
    return scheduler.request_action("semantic_annotation", task_id, action)


@router.post(
    "/{task_id}/pause",
    status_code=202,
    summary="暂停语义标注任务",
    openapi_extra=EMPTY_BODY,
    response_model=CaptionTask,
    response_model_exclude_unset=True,
)
def pause_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """请求在推理窗口边界暂停，保留已完成的窗口结果和切片。"""
    return control(request, scheduler, task_id, "pause")


@router.post(
    "/{task_id}/resume",
    status_code=202,
    summary="继续语义标注任务",
    openapi_extra=EMPTY_BODY,
    response_model=CaptionTask,
    response_model_exclude_unset=True,
)
def resume_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """校验模型版本后继续处理未完成的窗口和切片，沿用已预留的输出版本。"""
    return control(request, scheduler, task_id, "resume")


@router.post(
    "/{task_id}/terminate",
    status_code=202,
    summary="终止语义标注任务",
    openapi_extra=EMPTY_BODY,
    response_model=CaptionTask,
    response_model_exclude_unset=True,
)
def terminate_task(task_id: TaskId, request: Request, scheduler: Scheduler) -> dict[str, Any]:
    """终止运行中或已暂停的任务。保留已生成的切片，不发布未完成的输出版本。"""
    return control(request, scheduler, task_id, "terminate")
