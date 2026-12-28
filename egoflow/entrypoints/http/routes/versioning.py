"""Versioned dataset reads and commands on the local workbench."""

from collections.abc import Iterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Connection

from egoflow.application.versioning import service
from egoflow.datasets.versioning.contracts import (
    BranchCreate,
    BranchUpdate,
    Confirm,
    Edits,
    Merge,
    Release,
    Resolutions,
    Restore,
)
from egoflow.entrypoints.http import version_schemas as schemas
from egoflow.entrypoints.http.dependencies import Gallery
from egoflow.entrypoints.http.parameters import DatasetId
from egoflow.entrypoints.http.responses import error_responses
from egoflow.persistence.annotations import episodes
from egoflow.persistence.annotations.storage import released_sets
from egoflow.persistence.common import acquire_writer
from egoflow.persistence.versioning import history, plans
from egoflow.persistence.versioning.history import Record

router = APIRouter(
    prefix="/api/datasets/{dataset_id}",
    tags=["versioning"],
    responses=error_responses(400, 403, 404, 409, 500),
)


def writer(gallery: Gallery, dataset_id: DatasetId) -> Iterator[Connection]:
    with gallery.engine.begin() as c:
        acquire_writer(c)
        history.one(c, "SELECT id FROM datasets WHERE id=:d AND deleted_at IS NULL", d=dataset_id)
        yield c


Writer = Annotated[Connection, Depends(writer, scope="function")]


@router.get(
    "/history",
    summary="读取版本历史、分支与发布记录",
    response_model=schemas.Overview,
    description="包含父快照、部分合并来源、分支位置和任务结果。",
)
def overview(dataset_id: DatasetId, gallery: Gallery) -> Record:
    with gallery.engine.connect() as c:
        return history.overview(c, dataset_id)


@router.get(
    "/snapshots/{sid}/samples",
    summary="分页读取快照采用的样本和标注",
    response_model=schemas.SampleList,
    response_model_exclude_unset=True,
    description="仅读取指定快照选中的资产。stream 传完整样本的视频流 ID 或独立动作的 action_id。",
)
def samples(
    dataset_id: DatasetId,
    sid: str,
    gallery: Gallery,
    stream: str | None = None,
    offset: int = Query(0, ge=0),
    limit: int = Query(24, ge=1, le=200),
) -> list[Record]:
    with gallery.engine.connect() as c:
        return history.samples(c, dataset_id, sid, offset, limit, stream)


@router.get(
    "/snapshots/{sid}/episodes",
    summary="按长程任务分页预览快照，历史动作映射到原始视频",
    response_model=schemas.EpisodePage,
    response_model_exclude_unset=True,
)
def episode_page(
    dataset_id: DatasetId,
    sid: str,
    gallery: Gallery,
    offset: int = Query(0, ge=0),
    limit: int = Query(24, ge=1, le=200),
) -> Record:
    """返回固定来源的成员与动作。无描述的历史占位切片显示为待补标区间。"""
    with gallery.engine.connect() as c:
        return episodes.page(c, dataset_id, sid, offset, limit)


@router.get(
    "/comparisons",
    summary="对比样本与标注",
    response_model=schemas.Comparison,
    description="按样本身份比较新增、移除和各标注类型的变化。",
)
def compare(dataset_id: DatasetId, left: str, right: str, gallery: Gallery) -> list[Record]:
    with gallery.engine.connect() as c:
        return service.compare(c, dataset_id, left, right)


@router.post(
    "/branches",
    summary="从快照创建分支",
    response_model=schemas.CreatedBranch,
    description="新分支直接指向所选快照，不复制视频。",
)
def create_branch(dataset_id: DatasetId, body: BranchCreate, c: Writer) -> Record:
    return history.create_branch(c, dataset_id, body)


@router.post(
    "/branches/update",
    summary="重命名、归档或重新启用分支",
    response_model=schemas.Created,
    description="校验分支位置并保留历史，主分支受保护。",
)
def change_branch(dataset_id: DatasetId, body: BranchUpdate, c: Writer) -> Record:
    return history.update_branch(c, dataset_id, body)


@router.post(
    "/edits",
    summary="批量提交语义修订",
    response_model=schemas.Created,
    description="将本次修改统一提交为一个不可变快照。",
)
def edit(dataset_id: DatasetId, body: Edits, c: Writer) -> Record:
    return service.commit(c, dataset_id, body)


@router.post(
    "/restore",
    summary="恢复历史内容并保留中间快照",
    response_model=schemas.Created,
    description="在目标分支上新增快照并引用历史内容。",
)
def restore(dataset_id: DatasetId, body: Restore, c: Writer) -> Record:
    return service.commit(c, dataset_id, body)


@router.post(
    "/releases",
    summary="发布固定快照",
    response_model=schemas.Created,
    description="将唯一名称固定到指定快照。",
)
def publish(dataset_id: DatasetId, body: Release, c: Writer) -> Record:
    return history.release(c, dataset_id, body)


@router.get(
    "/releases/{rid}/manifest",
    summary="导出固定样本、视频和标注引用清单",
    response_model=schemas.Manifest,
    response_model_exclude_unset=True,
    description="返回 JSON 清单和用于复现的资产标识。",
)
def manifest(dataset_id: DatasetId, rid: str, gallery: Gallery) -> Record:
    with gallery.engine.connect() as c:
        release = history.one(
            c, "SELECT * FROM dataset_releases WHERE dataset_id=:d AND id=:id", d=dataset_id, id=rid
        )
        sid = release["snapshot_id"]
        items = history.samples(c, dataset_id, sid)
        info = history.snapshot(c, dataset_id, sid)
        encoding = info["manifest_version"]
        if encoding == 1:
            info.pop("manifest_version")
        for item in items:
            if encoding == 1:
                for field in ("segment_set_id", "segment_count", "covered_us"):
                    item.pop(field)
            item.pop("gap_count")
            item.pop("base_thumbnail_id")
            item.pop("hand_thumbnail_id")
            item.pop("egodex")
        return dict(
            schema_version=encoding,
            **({"segment_sets": released_sets(c, sid)} if encoding == 2 else {}),
            release=release,
            snapshot=info,
            items=items,
        )


@router.post(
    "/merge-preview",
    summary="试算合并范围",
    response_model=schemas.MergePlan,
    description="根据指定的两个快照计算合并结果，不保存计划。",
)
def estimate(dataset_id: DatasetId, body: Merge, gallery: Gallery) -> Record:
    with gallery.engine.connect() as c:
        return service.preview(c, plans.draft(c, dataset_id, body))


@router.post(
    "/merge-plans",
    summary="固定合并方向和范围，预览差异",
    response_model=schemas.MergePlan,
    description="冻结来源快照和目标分支位置，允许继续处理。",
)
def start(dataset_id: DatasetId, body: Merge, c: Writer) -> Record:
    return service.preview(c, plans.create(c, dataset_id, body))


@router.get(
    "/merge-plans/{pid}",
    summary="重新打开合并计划",
    response_model=schemas.MergePlan,
    description="返回已保存的合并范围和冲突选择。",
)
def preview(dataset_id: DatasetId, pid: str, gallery: Gallery) -> Record:
    with gallery.engine.connect() as c:
        return service.preview(c, plans.get(c, dataset_id, pid))


@router.post(
    "/merge-plans/{pid}/resolutions",
    summary="保存冲突选择",
    response_model=schemas.MergePlan,
    description="对每项冲突明确选择目标或来源。",
)
def resolve(dataset_id: DatasetId, pid: str, body: Resolutions, c: Writer) -> Record:
    return service.preview(c, plans.get(c, dataset_id, pid), body)


@router.post(
    "/merge-plans/{pid}/commit",
    summary="确认合并并推进目标分支",
    response_model=schemas.Created,
    description="校验分支未前进且冲突已解决，重复提交返回同一快照。",
)
def confirm(dataset_id: DatasetId, pid: str, body: Confirm, c: Writer) -> Record:
    return service.confirm(c, plans.get(c, dataset_id, pid), body)


@router.post(
    "/merge-plans/{pid}/cancel",
    summary="放弃合并计划",
    response_model=schemas.Created,
    description="放弃尚未提交的合并，不修改分支。",
)
def cancel(dataset_id: DatasetId, pid: str, c: Writer, body: schemas.Cancel) -> Record:
    plan = plans.get(c, dataset_id, pid)
    plans.check(plan, body.revision)
    plans.finish(c, plan, None)
    return {"id": pid}
