"""Fixed accepted-video caption tasks; no paths or model deployment overrides in the API."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from egoflow.core.captioning import (
    CaptionGeneration,
    CaptionLanguage,
    CaptionSampling,
    CaptionTask,
)
from egoflow.core.contracts import Contract, NonEmpty
from egoflow.datasets.versioning.contracts import BranchCreate, Target


class SemanticCaptionParameters(Contract):
    result_mode: Literal["legacy_clips", "annotations"] = "annotations"
    layers: tuple[Literal["segments", "semantic"], ...] = ("segments",)
    target: Target | BranchCreate | None = None
    batch_id: UUID | None = None
    input_version_id: UUID | None = None
    item_ids: tuple[UUID, ...] = ()
    limit: int = Field(default=20, strict=True, ge=1, le=10000)
    idempotency_key: NonEmpty
    model_revision: NonEmpty
    language: CaptionLanguage = "en"
    sampling: CaptionSampling = CaptionSampling()
    generation: CaptionGeneration = CaptionGeneration()
    overlap_us: int = Field(default=2_000_000, strict=True, ge=0)


class SemanticCaptionTaskCreate(SemanticCaptionParameters):
    task: CaptionTask = "full"

    @model_validator(mode="before")
    @classmethod
    def compatibility_mode(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        # Batch inputs and pre-snapshot clients have no branch to annotate.
        if "result_mode" not in value and not value.get("target"):
            return {**value, "result_mode": "legacy_clips"}
        if (
            value.get("result_mode", "annotations") == "annotations"
            and value.get("task") == "overview"
            and "layers" not in value
        ):
            return {**value, "layers": ("semantic",)}
        return value

    @model_validator(mode="after")
    def consistent(self) -> "SemanticCaptionTaskCreate":
        if not self.layers or len(self.layers) != len(set(self.layers)):
            raise ValueError("请选择不重复的标注层")
        if self.result_mode == "annotations":
            if not self.target or not self.input_version_id:
                raise ValueError("语义标注需要固定输入快照和目标分支")
            if self.task == "overview" and self.layers != ("semantic",):
                raise ValueError("Episode 标注只能更新任务指令")
            if self.task == "segments" and self.layers != ("segments",):
                raise ValueError("Segment 标注只能更新动作区间")
        elif self.layers != ("segments",):
            raise ValueError("只有快照标注模式可选标注层")
        elif self.input_version_id and self.task != "full":
            raise ValueError("旧版视频切片需要完整标注")
        if self.target and not self.input_version_id:
            raise ValueError("分支任务需要指定数据集样本集")
        if (self.batch_id is None) == (self.input_version_id is None):
            raise ValueError("select exactly one batch or dataset version")
        if self.input_version_id is not None and self.item_ids:
            raise ValueError("dataset version tasks require all samples")
        if len(set(self.item_ids)) != len(self.item_ids) or len(self.item_ids) > self.limit:
            raise ValueError("item_ids must be unique and within limit")
        return self
