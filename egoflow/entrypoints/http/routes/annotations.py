"""Snapshot-addressed annotation preview and atomic timeline edits."""

from fastapi import APIRouter, Query
from pydantic import RootModel

from egoflow.application.annotations import filmstrip, frames, service, splitting
from egoflow.datasets.annotations.model import (
    CandidateMember,
    EpisodeFork,
    EpisodePreview,
    SaveEdits,
    SaveResult,
)
from egoflow.datasets.annotations.splitting import Plan, RemoveActions, Result, Selection, Split
from egoflow.entrypoints.http.dependencies import Gallery
from egoflow.entrypoints.http.parameters import DatasetId, TaskId
from egoflow.entrypoints.http.responses import error_responses
from egoflow.entrypoints.http.routes.versioning import Writer
from egoflow.entrypoints.http.version_schemas import CreatedBranch
from egoflow.persistence.annotations.episode_branch import fork_episodes
from egoflow.persistence.annotations.repository import AnnotationRepository
from egoflow.persistence.annotations.splitting import SplitRepository, remove_actions

router = APIRouter(
    prefix="/api/datasets/{dataset_id}",
    tags=["annotations"],
    responses=error_responses(400, 403, 404, 409, 500),
)
SAMPLE = "/snapshots/{sid}/samples/{item_id}"


class Filmstrip(RootModel[list[filmstrip.Thumbnail]]):
    pass


class CandidateIndex(RootModel[list[CandidateMember]]):
    pass


@router.get(
    "/snapshots/{sid}/caption-tasks/{task_id}/candidates",
    summary="查询已完成候选的样本",
    response_model=CandidateIndex,
)
def candidates(
    dataset_id: DatasetId, sid: str, task_id: TaskId, gallery: Gallery
) -> list[CandidateMember]:
    """仅返回该任务在输入快照中已完成的成员，按输入顺序固定本次浏览列表。"""
    return AnnotationRepository(gallery.engine).candidates(dataset_id, sid, task_id)


@router.get(SAMPLE + "/timeline", summary="预览任务与动作时间轴")
def timeline(
    dataset_id: DatasetId,
    sid: str,
    item_id: str,
    gallery: Gallery,
    start_us: int = Query(0, ge=0),
    end_us: int | None = Query(None, gt=0),
    candidate_task_id: str | None = Query(
        None, description="只读预览指定任务的候选，sid 必须为任务输入快照。"
    ),
) -> EpisodePreview:
    """返回相交动作的完整局部区间、全程统计和固定快照中的媒体链接。"""
    return service.preview(
        AnnotationRepository(gallery.engine),
        dataset_id,
        sid,
        item_id,
        start_us,
        end_us,
        candidate_task_id,
    )


@router.get(
    SAMPLE + "/filmstrip",
    summary="采样任务时间轴缩略帧",
    response_model=Filmstrip,
    responses=error_responses(410, 422),
)
def thumbnails(
    dataset_id: DatasetId,
    sid: str,
    item_id: str,
    gallery: Gallery,
    start_us: int = Query(0, ge=0),
    end_us: int | None = Query(None, gt=0),
    count: int = Query(12, ge=1, le=24),
) -> list[filmstrip.Thumbnail]:
    """按视频显示时间抽取缩略图，返回实际局部微秒时间戳和 Base64 JPEG。"""
    video, track, scope = AnnotationRepository(gallery.engine).media(dataset_id, sid, item_id)
    return filmstrip.render(video, track, scope, start_us, end_us, count)


@router.post(
    "/annotation-edits", summary="提交长程描述及动作区间修订", responses=error_responses(422)
)
def edit(dataset_id: DatasetId, body: SaveEdits, gallery: Gallery) -> SaveResult:
    """同一次请求中的操作原子保存。重复请求返回首次回执。"""
    return service.save(AnnotationRepository(gallery.engine), dataset_id, body)


@router.post("/snapshots/{sid}/episode-branches", summary="将动作清单还原为可编辑的长程任务分支")
def episode_branch(dataset_id: DatasetId, sid: str, body: EpisodeFork, c: Writer) -> CreatedBranch:
    """按固定的来源视频保存全部区间和当前修订，保留原分支和历史快照。"""
    return CreatedBranch.model_validate(fork_episodes(c, dataset_id, sid, body))


@router.post("/segment-splits/preview", summary="按固定快照和复核条件预估动作样本")
def preview_split(dataset_id: DatasetId, body: Selection, gallery: Gallery) -> Plan:
    """只读预估，返回源视频帧范围、排除原因及确认所需的 plan_id。"""
    return splitting.preview(SplitRepository(gallery.engine), dataset_id, body)


@router.post("/segment-splits", summary="将确认的动作清单提交到新快照")
def split(dataset_id: DatasetId, body: Split, gallery: Gallery) -> Result:
    """保留源媒体及父快照。使用同一请求编号重试可获得原提交结果。"""
    return splitting.split(SplitRepository(gallery.engine), dataset_id, body)


@router.post("/remove-actions", summary="从动作清单移除样本并创建快照")
def remove(dataset_id: DatasetId, body: RemoveActions, c: Writer) -> Result:
    """只从子侧样本集合移除指定动作，保留原区间和原视频。"""
    return remove_actions(c, dataset_id, body)


@router.get(
    SAMPLE + "/frames",
    summary="读取动作样本的源帧映射、相机参数及传感器数据",
    responses=error_responses(410, 422),
)
def action_frames(
    dataset_id: DatasetId,
    sid: str,
    item_id: str,
    gallery: Gallery,
    offset: int = Query(0, ge=0),
    limit: int = Query(64, ge=1, le=256),
) -> frames.Frames:
    """按动作局部帧序号分页，保留原始时间戳。缺失的测量值返回空值。"""
    source = SplitRepository(gallery.engine).frame_source(dataset_id, sid, item_id)
    return frames.read(source, offset, limit)
