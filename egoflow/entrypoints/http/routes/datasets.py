"""Dataset commands and persisted gallery projections."""

from typing import Any

from fastapi import APIRouter, Query, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import Response

from egoflow.datasets.hand_overlay import hand_overlay
from egoflow.datasets.preview_contracts import (
    DatasetCreate,
    DatasetDelete,
    DatasetRename,
    DatasetSamplePage,
    HandOverlay,
)
from egoflow.entrypoints.http.dependencies import Gallery, Services, json_body, query_parameters
from egoflow.entrypoints.http.gallery_schemas import (
    DatasetDeleted,
    DatasetList,
    DatasetRenamed,
    DatasetVersion,
    DatasetVersionRecord,
)
from egoflow.entrypoints.http.media import media_response, thumbnail_response
from egoflow.entrypoints.http.parameters import (
    MEDIA_RANGE,
    DatasetId,
    RenderId,
    Version,
    json_object,
    query,
)
from egoflow.entrypoints.http.responses import error_responses, media_responses

router = APIRouter(responses=error_responses(400, 403, 404, 409, 500), tags=["datasets"])
SAMPLE_PATH = "/api/datasets/{dataset_id}/versions/{version}/samples/{sample_id}"


@router.get(
    SAMPLE_PATH + "/video",
    summary="播放数据集样本",
    openapi_extra=MEDIA_RANGE,
    response_class=Response,
    responses=media_responses("video/mp4", ranges=True),
)
async def sample_video(
    dataset_id: DatasetId,
    version: Version,
    sample_id: str,
    request: Request,
    gallery: Gallery,
    services: Services,
    compatible: bool = Query(False, description="浏览器不支持原编码时，生成临时 H.264 预览。"),
) -> Response:
    """按已发布版本和样本 ID 读取原视频或兼容副本，支持单段 Range 请求。"""
    video = await run_in_threadpool(gallery.sample_video, dataset_id, int(version), sample_id)
    if compatible:
        return await services.playback.response(video, request)
    return await run_in_threadpool(media_response, video, request.headers.get("range"))


@router.get(
    SAMPLE_PATH + "/hands",
    summary="读取样本手部投影",
    response_model=HandOverlay,
    responses=error_responses(410, 422),
)
def sample_hands(
    dataset_id: DatasetId,
    version: Version,
    sample_id: str,
    gallery: Gallery,
    snapshot_id: str | None = Query(None, description="固定快照中的手部标注。"),
    hand_task_id: str | None = Query(None, description="限定为指定手部任务的结果。"),
    start_us: int = Query(0, ge=0, description="播放时间（微秒），返回覆盖该时刻的帧块。"),
) -> HandOverlay:
    """逐帧返回显示方向下的像素坐标，先左手后右手，各 25 个 x、y 坐标对。
    不可见点为 -1，next_us 为下一块的起始时间。"""
    track = gallery.hand_track(dataset_id, int(version), sample_id, hand_task_id, snapshot_id)
    return hand_overlay(track, start_us)


@router.get(
    "/api/datasets",
    summary="列出数据集及版本",
    response_model=DatasetList,
    response_model_exclude_unset=True,
)
def list_datasets(gallery: Gallery) -> dict[str, Any]:
    """按版本返回未删除的数据集、导入进度、发布状态和样本统计。"""
    return {"datasets": gallery.list_datasets()}


@router.get(
    "/api/datasets/{dataset_id}/versions/{version}/samples",
    summary="分页查看版本样本",
    openapi_extra={
        "parameters": [
            query(
                "annotation",
                "手部标注筛选。all 为全部，hand 为已标注，none 为未标注。",
                type="string",
                enum=["all", "hand", "none"],
                default="all",
            ),
            query(
                "limit", "最多返回的样本数。", type="integer", minimum=1, maximum=100, default=24
            ),
            query("cursor", "上一页返回的 next_cursor，首页省略。", type="string"),
            query(
                "hand_task_id", "查看指定手部任务的结果，省略时查看当前激活的标注。", type="string"
            ),
        ]
    },
    response_model=DatasetSamplePage,
    response_model_exclude_unset=True,
)
def samples(
    dataset_id: DatasetId,
    version: Version,
    request: Request,
    gallery: Gallery,
    completed_only: bool = Query(False, description="仅展示指定手部任务已成功处理的样本。"),
) -> dict[str, Any]:
    """按手部标注状态筛选，返回首帧预览、手部来源与可选的 EgoDex 原生标注摘要。
    默认计入原生手部轨迹，指定 hand_task_id 时只统计该任务的手部结果。
    未完成样本可用 egodex_preview_snapshot_id 预览输入快照选中的原生轨迹。"""
    query = query_parameters(request)
    return gallery.page(
        dataset_id,
        int(version),
        annotation=query.get("annotation", "all"),
        limit=int(query.get("limit", "24")),
        cursor=query.get("cursor"),
        hand_task_id=query.get("hand_task_id"),
        completed_only=completed_only,
    ).model_dump(mode="json")


@router.get(
    "/api/datasets/{dataset_id}/versions/{version}/status",
    summary="查询版本状态",
    response_model=DatasetVersion,
    response_model_exclude_unset=True,
)
def version_status(dataset_id: DatasetId, version: Version, gallery: Gallery) -> dict[str, Any]:
    """返回导入和发布进度。语义标注生成的版本还会返回关联的 semantic_task_id。"""
    return gallery.version_details(dataset_id, int(version))


@router.get(
    "/api/thumbnails/{render_id}/image",
    summary="读取样本缩略图",
    response_class=Response,
    responses=media_responses("image/jpeg", ranges=False),
)
def thumbnail(render_id: RenderId, gallery: Gallery) -> Response:
    """根据渲染记录读取首帧或手部叠加 JPEG 图片，已登记的文件不可用时返回 410。"""
    return thumbnail_response(gallery.thumbnail(render_id))


@router.post(
    "/api/datasets",
    status_code=201,
    summary="创建数据集",
    response_model=DatasetVersion,
    response_model_exclude_unset=True,
)
def create_dataset(body: DatasetCreate, gallery: Gallery) -> dict[str, Any]:
    """用 name 创建数据集及初始草稿。format_type 选 egodex 导入配对视频和 HDF5，
    选 raw_video 只导入视频。创建后另行提交目录导入请求。"""
    return gallery.create(body)


@router.post(
    "/api/datasets/{dataset_id}/rename",
    summary="重命名数据集",
    response_model=DatasetRenamed,
    response_model_exclude_unset=True,
)
def rename(dataset_id: DatasetId, body: DatasetRename, gallery: Gallery) -> dict[str, Any]:
    """将数据集名称更新为 name，同一数据集的所有版本共用该名称。"""
    return gallery.rename(dataset_id, body)


@router.post(
    "/api/datasets/{dataset_id}/delete",
    summary="删除数据集及全部版本",
    response_model=DatasetDeleted,
    response_model_exclude_unset=True,
)
def delete(dataset_id: DatasetId, body: DatasetDelete, gallery: Gallery) -> dict[str, bool]:
    """永久删除数据集、全部版本、样本关联和相关任务记录，保留原始文件。须明确确认删除全部版本。"""
    gallery.delete(dataset_id)
    return {"deleted": True}


@router.post(
    "/api/datasets/{dataset_id}/import",
    status_code=202,
    summary="提交目录导入任务",
    openapi_extra=json_object(
        "指定待导入的本机目录。",
        directory={"type": "string", "description": "可读取的文件夹绝对路径。"},
    ),
    response_model=DatasetVersionRecord,
    response_model_exclude_unset=True,
)
def import_directory(
    dataset_id: DatasetId, request: Request, gallery: Gallery, services: Services
) -> dict[str, Any]:
    """校验本机目录后排队导入数据，返回 202 表示已受理。通过版本状态接口查询进度。"""
    body = json_body(request)
    if set(body) != {"directory"} or not isinstance(body["directory"], str):
        raise ValueError("directory is required")
    directory = services.directory_browser.resolve(body["directory"])
    result = gallery.queue_import(dataset_id, directory.as_uri())
    services.gallery_worker.ensure_running()
    return result
