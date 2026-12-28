"""Typed work units read from immutable task input snapshots."""

import json
from dataclasses import dataclass
from typing import Literal, TypedDict

from egoflow.core.captioning import CaptionRequest
from egoflow.core.tasks import TaskRun
from egoflow.datasets.contracts import Asset


class CleaningCheckpoint(TypedDict, total=False):
    scan_id: str | None
    attempts: int


class HandInputUpdate(TypedDict, total=False):
    timeline_asset_id: str | None
    duration_us: int | None
    status: Literal["pending", "running", "succeeded", "error", "unknown"]
    annotation_id: str | None
    normalization_id: str | None
    reused: Literal[0, 1]
    error_code: str | None
    has_predictions: Literal[0, 1] | None


class CleaningTaskInput(TypedDict):
    cleaning_item_id: str
    source_revision_id: str
    recording_id: str
    video_stream_id: str
    path: str
    expected_video_sha256: str
    attempts: int


class HandAnnotationInput(TypedDict):
    id: str
    dataset_item_id: str
    source_revision_id: str
    recording_id: str
    video_stream_id: str
    video_asset_id: str
    video_sha256: str
    calibration_id: str
    intrinsics_sha256: str
    timeline_asset_id: str | None
    duration_us: int | None


@dataclass(frozen=True)
class CaptionWindow:
    id: str
    input_json: str
    source_json: str
    run: TaskRun

    @property
    def request(self) -> CaptionRequest:
        # Decode inside the runner's per-window exception boundary so invalid persisted
        # input is recorded as a failed window before task settlement.
        return CaptionRequest.model_validate(
            json.loads(self.input_json) | {"task_id": self.run.task_id, "run_id": self.run.run_id}
        )

    @property
    def asset(self) -> Asset:
        return Asset.model_validate(json.loads(self.source_json)["video_asset"])

    @property
    def input_item_id(self) -> str:
        return str(json.loads(self.source_json)["input_item_id"])
