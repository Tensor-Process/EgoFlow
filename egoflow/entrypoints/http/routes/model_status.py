"""Query model and GPU status without loading a model."""

from typing import Any

from fastapi import APIRouter

from egoflow.entrypoints.http.dependencies import Models
from egoflow.entrypoints.http.responses import error_responses
from egoflow.entrypoints.http.runtime_schemas import ModelStatus

router = APIRouter(responses=error_responses(400, 403, 404, 409, 500), tags=["model runtime"])


@router.get(
    "/api/model-status",
    summary="查看模型与 GPU 状态",
    response_model=ModelStatus,
    response_model_exclude_unset=True,
)
def snapshot(models: Models) -> dict[str, Any]:
    """读取模型注册信息、运行实例、显存预算、GPU 用量和租约持有者，查询不会加载模型。"""
    return models.snapshot()
