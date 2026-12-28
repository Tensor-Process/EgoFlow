"""Read a local, operator-owned EgoHand profile without importing model dependencies."""

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from egoflow.application.model_manager import ModelSpec
from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig


class EgoHandRuntimeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    python: Path
    peak_memory_bytes: int = Field(strict=True, gt=0)
    startup_timeout_seconds: float = Field(default=180, gt=0, le=600)
    upstream_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    asset_hashes: dict[str, str]
    worker: dict[str, Any]

    def spec(self, base: Path) -> ModelSpec:
        worker = dict(self.worker)
        for key in ("checkpoint", "detector_weights", "soma_assets"):
            worker[key] = str((base / Path(worker[key]).expanduser()).absolute())
        if "work_directory" in worker:
            raise ValueError("ModelManager owns the worker output directory")
        if set(self.asset_hashes) != {"checkpoint_sha256", "detector_sha256"}:
            raise ValueError("checkpoint and detector SHA-256 are required")
        if any(
            len(v) != 64 or any(c not in "0123456789abcdef" for c in v)
            for v in self.asset_hashes.values()
        ):
            raise ValueError("invalid model asset SHA-256")
        identity: dict[str, Any] = dict(
            adapter_version="egohand-managed/1",
            worker=worker,
            asset_hashes=self.asset_hashes,
            upstream_revision=self.upstream_revision,
        )
        return ModelSpec(
            model_id="egohand",
            revision="egohand-" + content_digest(identity)[:24],
            python=(base / self.python.expanduser()).absolute(),
            adapter="egoflow_egohand_worker.managed_adapter:EgoHandAdapter",
            peak_memory_bytes=self.peak_memory_bytes,
            config_json=json.dumps(identity, sort_keys=True),
            startup_timeout_seconds=self.startup_timeout_seconds,
        )


def egohand_spec(settings: LocalStorageConfig) -> ModelSpec | None:
    path = Path(os.environ.get("EGOHAND_RUNTIME_CONFIG", "models/egohand/runtime.json"))
    path = settings.resolve_path(path)
    if not path.is_file():
        return None
    return EgoHandRuntimeConfig.model_validate_json(path.read_text()).spec(path.parent)
