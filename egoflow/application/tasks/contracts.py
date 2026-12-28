"""Shared task identities and capacity views without HTTP dependencies."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, NotRequired, TypedDict

from egoflow.core.captioning import CaptionLanguage


class TaskType(StrEnum):
    CLEANING = "cleaning"
    HAND_ANNOTATION = "hand_annotation"
    SEMANTIC_CAPTION = "semantic_annotation"


class TaskCapacityView(TypedDict):
    available: bool
    active_task_id: str | None
    reason: str | None
    max_running: int
    model_revision: NotRequired[str | None]


@dataclass(frozen=True)
class TaskCapacity:
    available: bool
    active_task_id: str | None
    reason: str | None
    max_running: int = 1

    def as_dict(self) -> TaskCapacityView:
        return {
            "available": self.available,
            "active_task_id": self.active_task_id,
            "reason": self.reason,
            "max_running": self.max_running,
        }


class CleaningMetadata(TypedDict):
    """Cleaning exposes no additional input metadata."""


class HandMetadata(TypedDict):
    connection: str
    backend: Literal["local_grpc"]
    deployment_revision: str


class HandPreview(TypedDict):
    version_id: str
    label: str
    submitted_count: int
    calibrated_count: int
    missing_calibration: list[str]
    selectable: bool


class CaptionLanguageOption(TypedDict):
    value: CaptionLanguage
    label: str


class CaptionMetadata(TypedDict):
    model_id: str
    default_language: CaptionLanguage
    languages: list[CaptionLanguageOption]
