"""Read-only API reference generated from FastAPI's schema, without external assets."""

from html import escape
from json import dumps
from typing import Any, cast

from fastapi import APIRouter, Request
from starlette.responses import HTMLResponse, Response

router = APIRouter(include_in_schema=False)
_GROUPS = {
    "cleaning": "数据清洗",
    "hand annotation": "手部标注",
    "semantic caption": "语义标注",
    "datasets": "数据集",
    "directory": "本地目录",
    "model runtime": "模型运行状态",
}
_LOCATIONS = {"path": "路径", "query": "查询", "header": "请求头", "cookie": "Cookie"}


def _type(field: dict[str, Any]) -> str:
    if "$ref" in field:
        return str(field["$ref"].split("/")[-1])
    if "oneOf" in field:
        return " / ".join(_type(option) for option in field["oneOf"])
    if "anyOf" in field:
        return " / ".join(_type(option) for option in field["anyOf"])
    if field.get("type") == "array":
        if "prefixItems" in field:
            return "[" + ", ".join(_type(item) for item in field["prefixItems"]) + "]"
        return f"{_type(field.get('items', {}))}[]"
    return str(field.get("format", field.get("type", "object")))


def _row(name: str, source: str, required: bool, field: dict[str, Any]) -> str:
    notes = [field.get("description", "")]
    if "enum" in field:
        notes.append("可选值 " + "、".join(map(str, field["enum"])))
    if "const" in field:
        notes.append("固定值 " + dumps(field["const"], ensure_ascii=False))
    for key, label in (
        ("minimum", "≥"),
        ("maximum", "≤"),
        ("exclusiveMinimum", ">"),
        ("exclusiveMaximum", "<"),
        ("minLength", "最短字符数"),
        ("maxLength", "最长字符数"),
    ):
        if key in field:
            notes.append(f"{label} {field[key]:g}")
    if "default" in field and field.get("type") != "object":
        notes.append("默认 " + dumps(field["default"], ensure_ascii=False))
    detail = " · ".join(filter(None, notes))
    return (
        f"<tr><td><code>{escape(name)}</code></td><td>{escape(source)}</td>"
        f"<td>{escape(_type(field))}</td><td>{'必填' if required else '可选'}</td>"
        f"<td>{escape(detail)}</td></tr>"
    )


def _inputs(operation: dict[str, Any], models: dict[str, Any]) -> str:
    rows = []
    for param in operation.get("parameters", []):
        field = {**param["schema"], "description": param.get("description", "")}
        rows.append(
            _row(param["name"], _LOCATIONS[param["in"]], param.get("required", False), field)
        )

    def fields(schema: dict[str, Any], prefix: str = "") -> None:
        for key, value in schema.get("properties", {}).items():
            if "$ref" in value:
                value = models[value["$ref"].split("/")[-1]] | value
            name = prefix + key
            rows.append(_row(name, "JSON", key in schema.get("required", []), value))
            if value.get("properties"):
                fields(value, name + ".")

    if body := operation.get("requestBody"):
        schema = body["content"]["application/json"]["schema"]
        if "$ref" in schema:
            schema = models[schema["$ref"].split("/")[-1]]
        if schema.get("properties"):
            fields(schema)
        else:
            rows.append(
                _row(
                    "{}",
                    "JSON",
                    True,
                    {"description": body.get("description", "发送空 JSON 对象。")},
                )
            )

    if not rows:
        return "<p>无需参数。</p>"
    return (
        "<div><table><thead><tr><th>参数</th><th>位置</th><th>类型</th>"
        "<th>要求</th><th>说明与限制</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )


def _outputs(operation: dict[str, Any], models: dict[str, Any]) -> str:
    def resolve(schema: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in schema:
            return cast(dict[str, Any], models[schema["$ref"].split("/")[-1]]) | schema
        return schema

    def fields(schema: dict[str, Any], prefix: str = "", depth: int = 0) -> list[str]:
        if depth >= 8:
            return []
        schema = resolve(schema)
        rows = []
        for branch in schema.get("anyOf", schema.get("oneOf", [])):
            branch = resolve(branch)
            if branch.get("type") != "null":
                rows.extend(fields(branch, prefix, depth + 1))
        for name, value in schema.get("properties", {}).items():
            value = resolve(value)
            key = prefix + name
            rows.append(_row(key, "JSON", name in schema.get("required", []), value))
            nested = value
            if value.get("type") == "array" and "items" in value:
                nested = resolve(value["items"])
                key += "[]"
            rows.extend(fields(nested, key + ".", depth + 1))
        return rows

    sections = ["<h3>响应</h3>"]
    for status, response in operation.get("responses", {}).items():
        sections.append(f"<h4>{escape(status)} · {escape(response.get('description', ''))}</h4>")
        if headers := response.get("headers"):
            sections.append(
                "<div><table><thead><tr><th>字段</th><th>位置</th><th>类型</th>"
                "<th>要求</th><th>说明与限制</th></tr></thead><tbody>"
                + "".join(
                    _row(
                        name,
                        "响应头",
                        header.get("required", False),
                        header.get("schema", {}) | {"description": header.get("description", "")},
                    )
                    for name, header in headers.items()
                )
                + "</tbody></table></div>"
            )
        for media_type, content in response.get("content", {}).items():
            sections.append(f"<p>{escape(media_type)}</p>")
            schema = resolve(content.get("schema", {}))
            rows = fields(schema)
            if rows:
                sections.append(
                    "<div><table><thead><tr><th>字段</th><th>位置</th><th>类型</th>"
                    "<th>要求</th><th>说明与限制</th></tr></thead><tbody>"
                    + "".join(rows)
                    + "</tbody></table></div>"
                )
            else:
                if schema.get("format") == "binary":
                    sections.append("<p>二进制媒体内容，按上方媒体类型读取。</p>")
                else:
                    sections.append("<p>返回类型 " + escape(_type(schema)) + "。</p>")
            examples = schema.get("examples", [])
            if "example" in content:
                examples = [content["example"]]
            for example in examples:
                sections.append(
                    "<pre>" + escape(dumps(example, ensure_ascii=False, indent=2)) + "</pre>"
                )
    return "".join(sections)


@router.get("/docs", response_class=HTMLResponse)
def reference(request: Request) -> str:
    """按业务分组展示接口及其入参，浏览文档不会调用业务接口。"""
    schema = request.app.openapi()
    groups: dict[str, list[str]] = {}
    for path, actions in schema["paths"].items():
        for method, operation in actions.items():
            tag = (operation.get("tags") or ["其他"])[0]
            groups.setdefault(tag, []).append(
                f'<details id="{escape(operation["operationId"])}"><summary>'
                f'<b class="{escape(method)}">{escape(method.upper())}</b> '
                f"{escape(operation['summary'])} <code>{escape(path)}</code></summary>"
                f"<p>{escape(operation.get('description', ''))}</p>"
                + _inputs(operation, schema["components"]["schemas"])
                + _outputs(operation, schema["components"]["schemas"])
                + "</details>"
            )
    page = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>EgoFlow 接口文档</title><link rel="stylesheet" href="/docs/style.css">'
        '<main><a href="/">返回工作台</a> · <a href="/openapi.json">OpenAPI JSON</a>'
        "<h1>EgoFlow 接口文档</h1>"
        "<p>展开接口查看参数、响应字段与状态码。POST 需要同源 Origin 和不超过 1 MiB 的 JSON 对象。"
        "任务接口返回 202 表示已受理，进度请查询对应任务。</p><nav>"
    ]
    for index, tag in enumerate(groups):
        page.append(f'<a href="#group-{index}">{escape(_GROUPS.get(tag, tag))}</a>')
    page.append("</nav>")
    for index, (tag, entries) in enumerate(groups.items()):
        page.append(f'<h2 id="group-{index}">{escape(_GROUPS.get(tag, tag))}</h2>')
        page.extend(entries)
    return "".join(page) + "</main></html>"


@router.get("/docs/style.css")
def stylesheet() -> Response:
    return Response(
        """
        body {background:#f5f7fa;color:#172b42;font:16px/1.65 system-ui,sans-serif}
        main {max-width:1080px;margin:2rem auto 5rem;padding:0 1rem}
        a {color:#1254ae} nav {display:flex;flex-wrap:wrap;gap:.5rem 1.4rem}
        h2 {margin:2rem 0 .6rem;font-size:1.2rem}
        h3,h4,pre {margin:1rem} pre {overflow-x:auto}
        details {margin:.5rem 0;background:white;border:1px solid #d6dfeb;border-radius:8px}
        summary {padding:.8rem;cursor:pointer;font-weight:600;overflow-wrap:anywhere}
        summary:hover {background:#eef5ff} summary code {margin-left:.75rem;color:#445b73}
        b {display:inline-block;width:4em;text-align:center;color:#11664a;background:#def6ea;
           font:600 14px/1.8 monospace;border-radius:4px;margin-right:.6em}
        .post {color:#184da4;background:#e5efff}
        details p {white-space:pre-line;margin:0 1rem 1rem} div {overflow-x:auto}
        table {width:100%;text-align:left;border-collapse:collapse;font-size:.9rem}
        th,td {padding:.6rem 1rem;border-top:1px solid #d6dfeb;white-space:nowrap}
        th {background:#f5f7fa} td:last-child {min-width:12em;white-space:normal}
        @media (max-width:760px) {summary code {display:block;margin:.5rem 0 0}}
        """,
        media_type="text/css",
    )
