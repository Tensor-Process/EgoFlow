"""Managed caption execution, durable publication and model-free normalization recovery."""

import hashlib
import json
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from egoflow.application.model_manager import ModelLease, ModelManager, ModelSpec
from egoflow.connectors.storage.local import verified_open
from egoflow.core.captioning import CaptionManifest, CaptionRequest, CaptionWorkerConfig
from egoflow.core.contracts import content_digest
from egoflow.core.errors import JobError, ModelInputError
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.operators.egocaptioner import normalize_caption
from egoflow.persistence.annotation_assets import publish_file
from egoflow.persistence.captions import CaptionRepository
from egoflow.persistence.model_requests import ModelRequestRepository
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository


class LocalCaptionInference:
    def __init__(self, settings: LocalStorageConfig, manager: ModelManager, spec: ModelSpec):
        self.settings, self.manager, self.spec = settings, manager, spec
        self.config = CaptionWorkerConfig.model_validate_json(spec.config_json)
        with ExitStack() as resources:
            self.captions = resources.enter_context(closing(CaptionRepository(settings)))
            self.requests = resources.enter_context(closing(ModelRequestRepository(settings)))
            self.tasks = resources.enter_context(closing(SemanticCaptionTaskRepository(settings)))
            self._resources = resources.pop_all()
        self.lease: ModelLease | None = None

    def close(self) -> None:
        try:
            if self.lease:
                self.manager.release(self.lease.id)
        finally:
            self._resources.close()

    def _adopt(self, key: str) -> dict[str, Any] | None:
        previous = self.captions.durable_request(key)
        if previous is None:
            return None
        asset = self.captions.asset(previous["result_manifest_asset_id"])
        if asset.size_bytes > self.config.limits.max_result_bytes:
            raise ModelInputError("INVALID_CAPTION_RESULT", "durable manifest too large")
        with verified_open(asset) as source:
            wrapper = json.load(source)
        manifest = CaptionManifest.model_validate(wrapper["worker_manifest"])
        old_request = CaptionRequest.model_validate(wrapper["input"])
        if manifest.generation_key != key or manifest.request_id != previous["id"]:
            raise ModelInputError("INVALID_CAPTION_RESULT", "durable generation identity mismatch")
        assets = {
            name: self.captions.asset(identifier) for name, identifier in wrapper["assets"].items()
        }
        return self.captions.save_generation(manifest, old_request, asset, assets)

    def annotate(self, request: CaptionRequest) -> tuple[str, bool]:
        key = request.generation_key(self.config.profile_sha256)
        generation = self.captions.generation(key) or self._adopt(key)
        cached = generation is not None
        if generation is None:
            if self.lease is None:
                self.lease = self.manager.acquire(
                    "egocaptioner", f"{request.task_id}/{request.run_id}"
                )
            if self.tasks.control_requested(request.task_id, request.run_id):
                raise JobError("TASK_CONTROL_REQUESTED", "task control requested before dispatch")
            try:
                request_id = self.requests.queue(
                    task_type="semantic_annotation",
                    task_id=request.task_id,
                    run_id=request.run_id,
                    server_id=self.manager.server_instance_id,
                    model_id="egocaptioner",
                    model_revision=self.spec.revision,
                    inputs=request.model_dump(mode="json"),
                    config={"profile": self.config.identity, "generation_key": key},
                )
            except Exception as exc:
                if self.tasks.is_control_conflict(request.task_id, request.run_id, exc):
                    raise JobError(
                        "TASK_CONTROL_REQUESTED", "task control requested before dispatch"
                    ) from exc
                raise
            try:
                self.requests.start(request_id, self.lease.model_instance_id, self.lease.gpu_uuid)
                path = self.manager.infer(
                    self.lease.id, request_id, request.model_dump(mode="json")
                )
                manifest = CaptionManifest.model_validate_json(path.read_text())
                if (
                    manifest.request_id != request_id
                    or manifest.generation_key != key
                    or manifest.profile_sha256 != self.config.profile_sha256
                    or manifest.model_revision != self.spec.revision
                    or manifest.request_sha256 != content_digest(request.model_dump(mode="json"))
                    or manifest.video_sha256 != request.video_sha256
                    or manifest.range_start_us != request.range_start_us
                    or manifest.range_end_us != request.range_end_us
                    or manifest.task != request.task
                ):
                    raise ModelInputError("INVALID_CAPTION_RESULT", "worker identity mismatch")
                assets = {}
                if (
                    sum(a.size_bytes for a in manifest.artifacts.values())
                    > self.config.limits.max_result_bytes
                ):
                    raise ModelInputError("INVALID_CAPTION_RESULT", "result byte limit exceeded")
                for name, artifact in manifest.artifacts.items():
                    file = (path.parent / artifact.path).resolve()
                    if (
                        not file.is_relative_to(path.parent.resolve())
                        or not file.is_file()
                        or file.stat().st_size != artifact.size_bytes
                    ):
                        raise ModelInputError(
                            "INVALID_CAPTION_RESULT", "invalid artifact path/size"
                        )
                    with file.open("rb") as handle:
                        if hashlib.file_digest(handle, "sha256").hexdigest() != artifact.sha256:
                            raise ModelInputError(
                                "INVALID_CAPTION_RESULT", "artifact hash mismatch"
                            )
                    assets[name] = publish_file(
                        self.settings, file, "text/plain" if name == "raw" else "application/json"
                    )
                with TemporaryDirectory(prefix="egoflow-caption-") as folder:
                    wrapper_path = Path(folder) / "manifest.json"
                    wrapper_path.write_text(
                        json.dumps(
                            {
                                "worker_manifest": manifest.model_dump(mode="json"),
                                "input": request.model_dump(mode="json"),
                                "assets": {name: str(a.id) for name, a in assets.items()},
                            },
                            ensure_ascii=False,
                        )
                    )
                    durable = publish_file(self.settings, wrapper_path, "application/json")
                self.requests.complete(request_id, durable, artifacts=tuple(assets.values()))
                generation = self.captions.save_generation(manifest, request, durable, assets)
            except Exception as exc:
                self.requests.fail(
                    request_id,
                    str(
                        getattr(exc, "worker_code", None)
                        or getattr(exc, "code", "CAPTION_INFERENCE_FAILED")
                    ),
                    str(exc),
                )
                if self.tasks.is_control_conflict(request.task_id, request.run_id, exc):
                    raise JobError(
                        "TASK_CONTROL_REQUESTED", "task control requested before dispatch"
                    ) from exc
                raise
        raw_asset = self.captions.asset(json.loads(generation["artifacts_json"])["raw"])
        if raw_asset.size_bytes > self.config.limits.max_result_bytes:
            raise ModelInputError("INVALID_CAPTION_RESULT", "stored raw output too large")
        with verified_open(raw_asset) as handle:
            raw = handle.read().decode("utf-8")
        result = normalize_caption(
            raw, request, generation["generation_status"], generation_key=key
        )
        return self.captions.save_normalization(generation["id"], result), cached
