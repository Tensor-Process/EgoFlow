"""Preserve the workbench error envelope and business-specific status codes."""

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse

from egoflow.connectors.errors import ReadError
from egoflow.core.errors import JobError
from egoflow.datasets.annotations.model import AnnotationError
from egoflow.datasets.cleaned_contracts import CleanedBatchError
from egoflow.datasets.cleaning_task_contracts import CleaningTaskCreate, CleaningTaskError
from egoflow.datasets.hand_annotation_task_contracts import HandAnnotationTaskError
from egoflow.datasets.preview_contracts import DatasetCreate, DatasetRename, GalleryError
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionTaskCreate
from egoflow.entrypoints.directory_browser import DirectoryBrowserError
from egoflow.entrypoints.directory_picker import DirectoryPickerError
from egoflow.entrypoints.http.schemas import ErrorResponse
from egoflow.infrastructure.execution_lock import ExecutionLockBusy
from egoflow.operators.hand_pose import HandPoseError


def error_payload(method: str, error: Exception) -> tuple[int, dict[str, Any]]:
    """集中维护错误响应；GET 与 POST 原有的状态码、文案和 code 字段保持各自口径。"""
    code = getattr(error, "code", "")
    if isinstance(error, AnnotationError):
        status = 409 if code == "REVISION_CONFLICT" else 422
    elif isinstance(error, DirectoryBrowserError):
        status = error.status
    elif isinstance(error, DirectoryPickerError):
        status = 409
    elif isinstance(error, HandAnnotationTaskError):
        if code.endswith("NOT_FOUND"):
            status = 404
        elif code in {"HAND_REQUEST_INVALID", "HAND_INPUT_INVALID", "CALIBRATION_MISSING"}:
            status = 422
        else:
            status = 409
    elif isinstance(error, (GalleryError, CleaningTaskError)):
        status = 404 if code.endswith("NOT_FOUND") else 409
    elif isinstance(error, (JobError, ExecutionLockBusy)):
        status = 404 if code == "JOB_NOT_FOUND" else 409
    elif isinstance(error, CleanedBatchError):
        status = 404 if code in {"BATCH_NOT_FOUND", "MEMBER_NOT_FOUND"} else 409
    elif method == "GET" and isinstance(error, ReadError):
        status = {"ASSET_CHANGED": 409, "ASSET_UNREADABLE": 410}.get(code, 422)
    elif method == "POST" and isinstance(error, HandPoseError):
        status = 404 if code == "JOB_NOT_FOUND" else 409
    elif method == "POST" and isinstance(error, IntegrityError):
        return 409, {"error": "记录冲突或引用无效，请检查视频绑定和标定版本"}
    elif isinstance(error, (KeyError, ValueError)):
        return 400, {"error": str(error)}
    else:
        messages = {
            "GET": "读取失败，请检查服务日志和数据库版本",
            "POST": "启动失败，请检查服务日志",
        }
        return 500, {"error": messages[method]}
    return status, {"error": str(error), "code": code}


def error_json(status: int, payload: dict[str, Any]) -> JSONResponse:
    """Validate error fields while preserving whether code was present."""
    return JSONResponse(
        ErrorResponse.model_validate(payload).model_dump(exclude_unset=True), status_code=status
    )


def error_response(method: str, error: Exception) -> JSONResponse:
    status, payload = error_payload(method, error)
    if status == 500:
        logging.error("%s request failed", method, exc_info=error)
    return error_json(status, payload)


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException) -> JSONResponse:
        status = (
            404
            if error.status_code == 405 and request.method in {"GET", "POST"}
            else error.status_code
        )
        return error_json(status, {"error": "not found"})

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        if request.scope["route"].path == "/api/datasets/{dataset_id}/delete":
            return error_json(
                400,
                {
                    "code": "DATASET_DELETE_CONFIRMATION_REQUIRED",
                    "error": "删除确认无效，请刷新页面后重新确认删除全部版本。",
                },
            )
        if request.url.path == "/api/hand-annotation-tasks":
            return error_response(
                request.method,
                HandAnnotationTaskError("HAND_REQUEST_INVALID", "请选择数据集版本并填写部署版本"),
            )
        # Preserve the original Pydantic messages as well as their HTTP envelope.
        # FastAPI adds HTTP locations to validation errors, changing their text.
        models: dict[str, type[BaseModel]] = {
            "/api/cleaning-tasks": CleaningTaskCreate,
            "/api/semantic-caption-tasks": SemanticCaptionTaskCreate,
            "/api/datasets": DatasetCreate,
            "/api/datasets/{dataset_id}/rename": DatasetRename,
        }
        model = models.get(request.scope["route"].path)
        if model is not None:
            try:
                model.model_validate(request.state.json_body)
            except ValidationError as validation:
                return error_response(request.method, validation)
        return error_json(400, {"error": str(error)})
