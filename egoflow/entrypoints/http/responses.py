"""Reusable documentation for the existing JSON errors and binary media responses."""

from typing import Any

from egoflow.entrypoints.http.schemas import ErrorResponse

_DESCRIPTIONS = {
    400: "参数、分页或 JSON 请求体无效",
    403: "Host、Origin 或本地目录访问不被允许",
    404: "请求的记录或接口不存在",
    409: "状态冲突、重复提交冲突或执行器忙碌",
    410: "已登记的媒体不可读取",
    422: "业务输入或资产校验失败",
    500: "内部执行或响应校验失败，请检查服务日志",
}


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    return {
        status: {"model": ErrorResponse, "description": _DESCRIPTIONS[status]}
        for status in statuses
    }


def media_responses(media_type: str, *, ranges: bool = False) -> dict[int | str, dict[str, Any]]:
    binary = {"content": {media_type: {"schema": {"type": "string", "format": "binary"}}}}
    responses: dict[int | str, dict[str, Any]] = {
        200: binary | {"description": "完整媒体文件"},
        **error_responses(400, 403, 404, 409, 410, 422, 500),
    }
    if ranges:
        headers = {
            "Content-Range": {
                "schema": {"type": "string"},
                "description": "返回的字节区间及总大小",
            },
            "Accept-Ranges": {"schema": {"type": "string", "enum": ["bytes"]}},
            "Content-Length": {"schema": {"type": "string"}, "description": "返回的字节数"},
        }
        responses[200]["headers"] = {k: v for k, v in headers.items() if k != "Content-Range"}
        responses[206] = binary | {"description": "单段字节范围", "headers": headers}
        responses[416] = {
            "description": "范围无效。语法错误返回 JSON error，越界返回空体及 Content-Range。",
            "headers": {"Content-Range": headers["Content-Range"]},
            "content": {
                "application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}
            },
        }
    return responses
