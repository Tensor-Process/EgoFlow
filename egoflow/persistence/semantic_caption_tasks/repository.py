"""Public SemanticCaptionTaskRepository facade for task storage operations."""

from collections.abc import Iterator
from typing import Any

from sqlalchemy.exc import IntegrityError

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.core.tasks import TaskRun
from egoflow.datasets.contracts import Asset
from egoflow.datasets.task_inputs import CaptionWindow
from egoflow.datasets.task_views import (
    CaptionClip,
    CaptionResults,
    CaptionTaskResult,
    CaptionVersionOption,
    ItemPage,
)
from egoflow.persistence.semantic_caption_tasks import (
    admission,
    clips,
    execution,
    queries,
    settlement,
)
from egoflow.persistence.sqlite import metadata_engine


class SemanticCaptionTaskRepository:
    def __init__(self, settings: LocalStorageConfig):
        self.settings = settings
        self.engine = metadata_engine(settings)

    def close(self) -> None:
        self.engine.dispose()

    def input_members(self, version_id: str, *, scoped: bool = False) -> list[dict[str, Any]]:
        return queries.input_members(self.engine, version_id, scoped=scoped)

    def version_options(self) -> list[CaptionVersionOption]:
        return queries.version_options(self.engine)

    def prior_plan(self, key: str) -> tuple[str, str] | None:
        return admission.prior_plan(self.engine, key)

    def existing(self, key: str, definition: dict[str, Any]) -> str | None:
        return admission.existing(self.engine, key, definition)

    def create(
        self,
        identifier: str,
        definition: dict[str, Any],
        server_id: str,
        windows: list[dict[str, Any]],
    ) -> str:
        run = admission.create(self.engine, identifier, definition, server_id, windows)
        return run.run_id

    def create_run(
        self,
        identifier: str,
        definition: dict[str, Any],
        server_id: str,
        windows: list[dict[str, Any]],
    ) -> TaskRun:
        return admission.create(self.engine, identifier, definition, server_id, windows)

    def get(self, identifier: str) -> CaptionTaskResult:
        return queries.get(self.engine, identifier)

    def page(self, page: int, page_size: int) -> ItemPage[CaptionTaskResult]:
        return queries.page(self.engine, page, page_size)

    def active(self) -> CaptionTaskResult | None:
        return queries.active(self.engine)

    def request_action(self, identifier: str, action: str) -> None:
        return settlement.request_action(self.engine, identifier, action)

    def resume(self, identifier: str, server_id: str) -> str:
        run = admission.resume(self.engine, identifier, server_id)
        return run.run_id

    def resume_run(self, identifier: str, server_id: str) -> TaskRun:
        return admission.resume(self.engine, identifier, server_id)

    def claim(self, task_id: str, run_id: str) -> dict[str, Any] | None:
        return execution.claim(self.engine, task_id, run_id)

    def finish_window(
        self,
        identifier: str,
        run: str,
        normalization: str | None,
        cached: bool = False,
        error: str | None = None,
    ) -> None:
        return execution.finish_window(self.engine, identifier, run, normalization, cached, error)

    def is_control_conflict(self, task: str, run: str, error: Exception) -> bool:
        """Only classify a failed database constraint as control if the run confirms it."""
        return isinstance(error, IntegrityError) and self.control_requested(task, run)

    def control_requested(self, task: str, run: str) -> bool:
        return execution.control_requested(self.engine, task, run)

    def defer_window(self, identifier: str, run: str) -> None:
        return execution.defer_window(self.engine, identifier, run)

    def settle(self, task: str, run: str, error: str | None = None) -> None:
        return settlement.settle(self.engine, task, run, error)

    def clips(self, task: str, page: int = 1, page_size: int = 12) -> ItemPage[CaptionClip]:
        return queries.clips(self.engine, task, page, page_size)

    def clip_asset(self, task: str, clip: str, thumbnail: bool = False) -> Asset:
        return queries.clip_asset(self.engine, task, clip, thumbnail)

    def results(self, task: str, offset: int = 0, limit: int = 100) -> CaptionResults:
        return queries.results(self.engine, task, offset, limit)

    def ready_samples(self, task_id: str) -> Iterator[list[dict[str, Any]]]:
        return clips.ready_samples(self.engine, task_id)

    def commit_clips(
        self, task_id: str, run_id: str, item_id: str, parts: list[dict[str, Any]]
    ) -> None:
        clips.commit_clips(self.engine, task_id, run_id, item_id, parts)

    def claim_window(self, run: TaskRun) -> CaptionWindow | None:
        row = self.claim(run.task_id, run.run_id)
        if row is None:
            return None
        return CaptionWindow(row["id"], row["input_json"], row["source_json"], run)
