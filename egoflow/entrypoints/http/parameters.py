"""Document inputs parsed manually for compatibility with workbench clients."""

from typing import Annotated, Any

from fastapi import Path

TaskId = Annotated[str, Path(description="创建任务时返回的任务 ID。")]
DatasetId = Annotated[str, Path(description="数据集 ID，同一数据集的各版本共用。")]
Version = Annotated[str, Path(description="数据集内的版本号，例如 1。")]
ClipId = Annotated[str, Path(description="切片列表返回的切片 ID。")]
RenderId = Annotated[str, Path(description="样本预览中的缩略图渲染记录 ID。")]


def query(name: str, description: str, *, required: bool = False, **schema: Any) -> dict[str, Any]:
    return {
        "in": "query",
        "name": name,
        "description": description,
        "required": required,
        "schema": schema,
    }


def pagination(size: int, **limits: Any) -> dict[str, Any]:
    return {
        "parameters": [
            query("page", "页码，从 1 开始。", type="integer", minimum=1, default=1),
            query("page_size", "每页条数。", type="integer", default=size, **limits),
        ]
    }


def offsets(maximum: int, *extra: dict[str, Any]) -> dict[str, Any]:
    return {
        "parameters": [
            *extra,
            query("offset", "跳过的条数。", type="integer", minimum=0, default=0),
            query(
                "limit", "最多返回的条数。", type="integer", minimum=1, maximum=maximum, default=100
            ),
        ]
    }


def json_object(description: str, **fields: dict[str, Any]) -> dict[str, Any]:
    """Describe a required JSON object with exactly the listed fields."""
    schema = {
        "type": "object",
        "properties": fields,
        "additionalProperties": False,
        **({"required": list(fields)} if fields else {}),
    }
    return {
        "requestBody": {
            "required": True,
            "description": description,
            "content": {"application/json": {"schema": schema}},
        }
    }


TASK_PAGE = pagination(10, enum=[10, 20, 50])
EMPTY_BODY = json_object("发送空 JSON 对象 {}，不能省略请求体。")
MEDIA_RANGE = {
    "parameters": [
        {
            "name": "Range",
            "in": "header",
            "required": False,
            "description": "单个字节区间，例如 bytes=0-1023。省略时返回完整文件。",
            "schema": {"type": "string"},
        }
    ]
}
