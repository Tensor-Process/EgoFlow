"""Versioned, format-independent export requests, previews and receipts."""

import json
from typing import Literal, Self

from pydantic import Field, StrictBool, model_validator

from egoflow.core.contracts import Contract, Count, NonEmpty, Sha256
from egoflow.datasets.annotations.exporting import (
    Delivery,
    Estimate,
    ExportCommand,
    ExportSpec,
    ParentChoice,
    Receipt,
    Unit,
)
from egoflow.datasets.versioning.contracts import Name


class Target(Contract):
    id: Name
    version: Name


class Selection(Contract):
    unit: Unit
    item_ids: tuple[NonEmpty, ...] | None = Field(default=None, min_length=1)
    parent_release_id: NonEmpty | None = None

    @model_validator(mode="after")
    def scope(self) -> Self:
        if self.parent_release_id and self.unit != "episode":
            raise ValueError("只有完整任务可指定父发布")
        return self


class Content(Contract):
    video: StrictBool = True
    hands: StrictBool = True
    semantics: StrictBool = True
    camera: StrictBool = True

    @model_validator(mode="after")
    def require_video(self) -> Self:
        if not self.video:
            raise ValueError("请保留必选的视频")
        return self


class Split(Contract):
    eval_percent: int = Field(default=10, ge=0, le=100, strict=True)


class SpecV2(Contract):
    schema_version: Literal[2]
    target: Target
    selection: Selection
    content: Content
    split: Split

    @property
    def unit(self) -> Unit:
        return self.selection.unit

    def source_spec(self, *, standalone: bool) -> ExportSpec:
        """Reuse the published selection policy without changing legacy request digests."""
        return ExportSpec(
            unit=self.unit,
            item_ids=self.selection.item_ids,
            parent_release_id=self.selection.parent_release_id,
            eval_percent=self.split.eval_percent,
            hands=self.content.hands,
            calibration=self.content.camera,
            sensors=self.content.camera,
            media="mp4" if standalone else "reference",
        )


class CommandV2(Contract):
    spec: SpecV2
    plan_id: Sha256
    request_id: Name
    confirm_parent: StrictBool = False


type ContentKey = Literal["video", "hands", "semantics", "camera"]


class Descriptor(Contract):
    target: Target
    label: NonEmpty
    files: NonEmpty
    video: NonEmpty
    required: tuple[ContentKey, ...]
    segment_required: tuple[ContentKey, ...] = ()
    paths: tuple[str, ...]
    partitioned: bool = False
    locations: dict[ContentKey, str] = Field(default_factory=dict)
    unavailable: str | None = None


class Issue(Contract):
    code: str
    episode_id: str
    name: str
    detail: str


class Resolved(Contract):
    notes: tuple[str, ...] = ()
    fps: int | None = None
    width: int | None = None
    height: int | None = None
    train: Count
    evaluation: Count


class PreviewV2(Estimate):
    resolved: Resolved
    issues: list[Issue]
    # Only returned when an explicit exclusion can fix a blocking issue.
    retained_ids: list[str]


class ReceiptV2(Receipt):
    receipt_version: Literal[2] = 2
    spec: SpecV2
    implementation: NonEmpty
    rules_version: NonEmpty
    resolved: Resolved


type Command = ExportCommand | CommandV2
type Result = Delivery | ReceiptV2


class InfoV2(Contract):
    episode_projection: bool
    unit: Unit
    members: int
    parents: list[ParentChoice]
    history: list[Result]
    targets: list[Descriptor]


def decode_receipt(raw: str) -> Result:
    data = json.loads(raw)
    if "receipt_version" not in data:
        return Delivery.model_validate(data)
    return ReceiptV2.model_validate(data)
