"""公共契约原语；构造和验证均不访问文件、数据库或网络。"""

import hashlib
import json
from datetime import UTC
from fractions import Fraction
from typing import Annotated, Literal, Self
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictInt,
    model_validator,
)

NonEmpty = Annotated[str, Field(strict=True, min_length=1)]
Count = Annotated[StrictInt, Field(ge=0)]
Positive = Annotated[StrictInt, Field(gt=0)]
Sha256 = Annotated[str, Field(strict=True, pattern=r"^[0-9a-f]{64}$")]
UtcTime = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]


def local_file_uri(value: str) -> str:
    """仅接受无凭证、无查询参数的绝对本地 file URI；不检查文件是否存在。"""
    parts = urlsplit(value)
    if (
        parts.scheme != "file"
        or parts.netloc not in ("", "localhost")
        or not unquote(parts.path).startswith("/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError("expected an absolute local file URI without query or fragment")
    return value


FileUri = Annotated[NonEmpty, AfterValidator(local_file_uri)]


class Contract(BaseModel):
    """拒绝未知字段并禁止字段重新赋值；嵌套扩展 JSON 并非深度冻结。"""

    model_config = ConfigDict(
        extra="forbid", frozen=True, validate_default=True, allow_inf_nan=False
    )


def canonical_json(value: JsonValue) -> str:
    """生成固定 UTF-8 JSON 文本，拒绝 NaN/Infinity，不用 repr 或路径作为内容摘要。"""
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def content_digest(value: JsonValue) -> str:
    """对规范化 JSON 的 UTF-8 字节求 SHA-256。"""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


class Extension(Contract):
    """有命名空间的来源扩展；标准字段不能藏在这里规避类型校验。"""

    namespace: NonEmpty
    key: NonEmpty
    value: JsonValue


class Evidence(Contract):
    """保留一个声明的依据，不将声明本身等同于经过验证的事实。"""

    kind: Literal["source", "file", "user", "adapter", "calculated"]
    reference: NonEmpty
    description: NonEmpty
    asset_id: UUID | None = None


class SemanticValue(Contract):
    """已知语义必须给出值与证据；未知必须给出原因，不能暗填默认单位。"""

    state: Literal["known", "unknown"]
    value: NonEmpty | None = None
    reason: NonEmpty | None = None
    evidence: tuple[Evidence, ...] = ()

    @model_validator(mode="after")
    def consistent_state(self) -> Self:
        if self.state == "known":
            if self.value is None or not self.evidence or self.reason is not None:
                raise ValueError("known semantics require value/evidence and no unknown reason")
        elif self.value is not None or self.reason is None:
            raise ValueError("unknown semantics require a reason and no asserted value")
        return self


def unknown_semantic() -> SemanticValue:
    """为尚未完成语义检查的可选字段产生显式 unknown。"""
    return SemanticValue(state="unknown", reason="not established by source evidence")


class TimeBase(Contract):
    """每个原生 tick 对应 numerator/denominator 秒，避免浮点帧率误差。"""

    numerator: Positive
    denominator: Positive

    def microseconds(self, ticks: int) -> Fraction:
        """返回精确有理数微秒，调用方明确决定边界取整，不隐式截断。"""
        if isinstance(ticks, bool) or not isinstance(ticks, int):
            raise ValueError("ticks must be an integer")
        return Fraction(ticks * self.numerator * 1_000_000, self.denominator)


class FrameRate(Contract):
    """声明的每秒帧数，和表示每 tick 秒数的 TimeBase 区分。"""

    numerator: Positive
    denominator: Positive


class TimeRange(Contract):
    """Recording 上的相对微秒区间 [start_us, end_us)。"""

    start_us: Count
    end_us: Positive

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end_us <= self.start_us:
            raise ValueError("end_us must be greater than start_us")
        return self


class ValidationIssue(Contract):
    """可序列化的结构/语义问题；算法质量结果及执行异常由后续专门契约承载。"""

    code: Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]*$")]
    severity: Literal["info", "warning", "error"]
    message: NonEmpty
    entity_id: UUID | None = None
    field_path: str | None = None
    interval: TimeRange | None = None
    evidence: tuple[Evidence, ...] = ()


class Entity(Contract):
    """平台 ID 与 UTC 创建时间由调用者明确提供，不和来源 native_id 混用。"""

    id: UUID
    created_at: UtcTime
