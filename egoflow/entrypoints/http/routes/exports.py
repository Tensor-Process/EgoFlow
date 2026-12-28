"""Training deliveries are addressed by release, independent of branch heads."""

from fastapi import APIRouter
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from egoflow.application.annotations import exporting
from egoflow.bootstrap import export_formats
from egoflow.datasets.annotations.exporting import (
    Estimate,
    ExportInfo,
    ExportSpec,
)
from egoflow.datasets.exports.contracts import Command, InfoV2, PreviewV2, Result, SpecV2
from egoflow.entrypoints.http.dependencies import Gallery, Services
from egoflow.entrypoints.http.parameters import DatasetId
from egoflow.entrypoints.http.responses import error_responses, media_responses
from egoflow.persistence.annotations.exports import ExportRepository

router = APIRouter(
    prefix="/api/datasets/{dataset_id}/releases/{rid}/exports",
    tags=["versioning"],
    responses=error_responses(400, 403, 404, 409, 500),
)


@router.get("", summary="查询发布版本的训练粒度、父版本和导出历史")
def info(
    dataset_id: DatasetId, rid: str, gallery: Gallery, schema_version: int = 1
) -> ExportInfo | InfoV2:
    """返回清单成员粒度、可追溯的父任务发布版本及已完成的导出记录。"""
    if schema_version not in (1, 2):
        raise ValueError("不支持的导出接口版本")
    targets = export_formats.describe() if schema_version == 2 else None
    return ExportRepository(gallery.engine).info(dataset_id, rid, targets)


@router.post("/preview", summary="校验训练数据来源并按粒度预估交付范围")
def preview(
    dataset_id: DatasetId, rid: str, body: ExportSpec | SpecV2, gallery: Gallery
) -> Estimate | PreviewV2:
    """只读预检。按 Episode 筛选保留完整时间轴，按 Segment 筛选只保留命中的动作。"""
    if isinstance(body, SpecV2):
        return exporting.preview_target(
            ExportRepository(gallery.engine), dataset_id, rid, body, export_formats
        ).report
    return exporting.preview(ExportRepository(gallery.engine), dataset_id, rid, body)[1].estimate


@router.post("", summary="从固定发布版本生成训练数据包")
def export(
    dataset_id: DatasetId, rid: str, body: Command, gallery: Gallery, services: Services
) -> Result:
    """核对预估摘要，生成已校验的 ZIP。重试时复用同一请求编号。"""
    return exporting.export(
        ExportRepository(gallery.engine),
        services.settings.assets_directory / "exports",
        dataset_id,
        rid,
        body,
        export_formats,
    )


@router.get(
    "/{identifier}/download",
    summary="下载已校验的训练数据包",
    response_class=StreamingResponse,
    responses=media_responses("application/zip"),
)
def download(
    dataset_id: DatasetId, rid: str, identifier: str, gallery: Gallery, services: Services
) -> StreamingResponse:
    """核对数据集与发布版本归属，校验文件 SHA-256 后下载 ZIP。"""
    result = ExportRepository(gallery.engine).delivery(dataset_id, rid, identifier)
    handle = exporting.open_delivery(services.settings.assets_directory / "exports", result)
    filename = f"egoflow-{result.spec.unit}-{result.id}.zip"
    return StreamingResponse(
        iter(lambda: handle.read(1024 * 1024), b""),
        media_type="application/zip",
        background=BackgroundTask(handle.close),
        headers={
            "Content-Length": str(result.size_bytes),
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )
