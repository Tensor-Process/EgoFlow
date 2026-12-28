"""Local directory browser and native-picker adapters."""

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Request

from egoflow.entrypoints.http.dependencies import Services, json_body, query_parameters
from egoflow.entrypoints.http.gallery_schemas import (
    CancelledPicker,
    DirectoryPageView,
    SelectedDirectory,
    WebPicker,
)
from egoflow.entrypoints.http.parameters import EMPTY_BODY, offsets, query
from egoflow.entrypoints.http.responses import error_responses

router = APIRouter(
    prefix="/api/dataset-directory",
    responses=error_responses(400, 403, 404, 409, 500),
    tags=["directory"],
)


@router.get(
    "/entries",
    summary="浏览本地子目录",
    openapi_extra=offsets(
        200, query("path", "本机目录的绝对路径，省略时从项目根目录开始。", type="string")
    ),
    response_model=DirectoryPageView,
    response_model_exclude_unset=True,
)
def entries(request: Request, services: Services) -> dict[str, Any]:
    """分页列出当前目录下可访问的非隐藏子目录。使用 next_offset 继续读取下一页。"""
    query = query_parameters(request)
    return asdict(
        services.directory_browser.list(
            query.get("path"),
            offset=int(query.get("offset", "0")),
            limit=int(query.get("limit", "100")),
        )
    )


@router.post(
    "",
    summary="打开文件夹选择器",
    openapi_extra=EMPTY_BODY,
    response_model=WebPicker | CancelledPicker | SelectedDirectory,
    response_model_exclude_unset=True,
)
def choose(request: Request, services: Services) -> dict[str, str | bool]:
    """请求本机打开目录选择窗口，返回所选路径或取消状态。返回 web 模式时请用目录浏览接口。"""
    if json_body(request):
        raise ValueError("directory picker body must be empty")
    return services.directory_picker.choose()
