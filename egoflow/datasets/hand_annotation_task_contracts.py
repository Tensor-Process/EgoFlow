"""Version-scoped hand annotation inputs and user task commands."""

from uuid import UUID

from pydantic import Field

from egoflow.core.contracts import Contract
from egoflow.datasets.contracts import Asset
from egoflow.datasets.versioning.contracts import BranchCreate, Target


class HandAnnotationTaskError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


class HandAnnotationTaskCreate(Contract):
    target: Target | BranchCreate | None = None
    version_id: UUID
    deployment_revision: str = Field(min_length=1, max_length=200, pattern=r"\S")
    idempotency_key: str = Field(min_length=8, max_length=128)


class HandPoseInputRef(Contract):
    dataset_item_id: UUID
    source_revision_id: UUID
    recording_id: UUID
    video_stream_id: UUID
    video_asset: Asset
    timeline_asset_id: UUID
    duration_us: int = Field(gt=0)
