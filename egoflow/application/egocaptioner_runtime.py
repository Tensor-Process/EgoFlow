"""Operator-owned EgoCaptioner profile; this module never imports model dependencies."""

import os
from pathlib import Path

from pydantic import Field

from egoflow.application.model_manager import ModelSpec
from egoflow.core.captioning import CaptionWorkerConfig
from egoflow.core.contracts import Contract
from egoflow.core.storage_config import LocalStorageConfig


class EgoCaptionerRuntimeConfig(Contract):
    python: Path
    peak_memory_bytes: int = Field(strict=True, gt=0)
    startup_timeout_seconds: float = Field(default=180, gt=0, le=600)
    worker: CaptionWorkerConfig

    def spec(self, base: Path) -> ModelSpec:
        values = self.worker.model_dump(mode="python")
        for name in ("checkpoint", "asset_manifest", "cache_directory"):
            values[name] = (base / values[name]).resolve()
        worker = CaptionWorkerConfig.model_validate(values)
        return ModelSpec(
            model_id="egocaptioner",
            revision=worker.revision,
            python=(base / self.python).absolute(),
            adapter="egoflow_egocaptioner_worker.managed_adapter:EgoCaptionerAdapter",
            peak_memory_bytes=self.peak_memory_bytes,
            config_json=worker.model_dump_json(),
            startup_timeout_seconds=self.startup_timeout_seconds,
        )


def egocaptioner_spec(settings: LocalStorageConfig) -> ModelSpec | None:
    path = settings.resolve_path(
        Path(os.environ.get("EGOCAPTIONER_RUNTIME_CONFIG", "models/egocaptioner/runtime.json"))
    )
    if not path.is_file():
        return None
    return EgoCaptionerRuntimeConfig.model_validate_json(path.read_text()).spec(path.parent)
