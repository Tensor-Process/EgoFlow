"""Local EgoHand model requests, SOMA normalization and result reuse."""

import json
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from egoflow.application.model_manager import ModelLease, ModelManager, ModelRuntimeError, ModelSpec
from egoflow.connectors.storage.local import local_path, verified_open
from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.hand_annotation_task_contracts import HandPoseInputRef
from egoflow.infrastructure.execution_lock import execution_lock
from egoflow.operators.hand_pose import (
    LEGACY_PARSER_VERSION,
    PARSER_VERSION,
    HandPoseConfig,
    HandPoseError,
    normalize_zip,
)
from egoflow.persistence.annotation_assets import publish_file
from egoflow.persistence.calibration import CalibrationRepository
from egoflow.persistence.hand_model_requests import HandModelRequests
from egoflow.persistence.hand_pose import HandPoseRepository


class LocalHandPoseInference:
    def __init__(
        self,
        settings: LocalStorageConfig,
        manager: ModelManager,
        spec: ModelSpec | None,
        task_id: str,
        run_id: str,
    ):
        self.settings, self.manager, self.spec = settings, manager, spec
        self.task_id, self.run_id = task_id, run_id
        self.repository = HandPoseRepository(settings)
        self.requests = HandModelRequests(settings)
        self.lease: ModelLease | None = None

    def prepare(self, config: HandPoseConfig) -> dict[str, Any]:
        if self.spec is None:
            raise ModelRuntimeError("MODEL_NOT_CONFIGURED", "请配置 models/egohand/runtime.json")
        identity = config.inference_identity
        if identity.get("model_revision") != self.spec.revision or identity.get(
            "profile"
        ) != json.loads(self.spec.config_json):
            raise ModelRuntimeError("MODEL_PROFILE_CHANGED", "模型配置已变化，请创建新的标注任务")
        self.lease = self.manager.acquire("egohand", f"{self.task_id}/{self.run_id}")
        return dict(
            backend="local_grpc",
            model_id="egohand",
            model_revision=self.spec.revision,
            model_instance_id=self.lease.model_instance_id,
            gpu_uuid=self.lease.gpu_uuid,
            server_instance_id=self.manager.server_instance_id,
        )

    def close(self) -> None:
        try:
            if self.lease is not None:
                self.manager.release(self.lease.id)
        finally:
            self.requests.close()
            self.repository.close()

    def annotate_source(
        self,
        ref: HandPoseInputRef,
        calibration_id: str,
        config: HandPoseConfig,
        *,
        on_reserved: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        with execution_lock(self.settings, resource="hand-pose"):
            return self._annotate(ref, calibration_id, config, on_reserved)

    def _annotate(
        self,
        ref: HandPoseInputRef,
        calibration_id: str,
        config: HandPoseConfig,
        on_reserved: Callable[[str], None] | None,
    ) -> dict[str, Any]:
        import numpy as np

        with closing(CalibrationRepository(self.settings)) as cameras:
            camera = cameras.validate_video(str(ref.video_stream_id), calibration_id)
        intrinsics = self.repository.asset(camera["asset_id"])
        identity = config.inference_identity
        fingerprint = content_digest(
            dict(
                video_sha256=ref.video_asset.sha256,
                calibration_id=calibration_id,
                intrinsics_sha256=intrinsics.sha256,
                inference=identity,
            )
        )
        row = self.repository.find_stream(str(ref.video_stream_id), fingerprint)
        if row and on_reserved:
            on_reserved(row["id"])
        if row:
            # A completed v1 request remains immutable. Export can recover its rotations.
            for version in (PARSER_VERSION, LEGACY_PARSER_VERSION):
                if normal := self.repository.normalization(row["id"], version):
                    return {**row, "normalization": normal}
        times, valid, end = self.repository.timeline(ref)
        if row is None:
            if self.lease is None or self.spec is None:
                raise ModelRuntimeError("MODEL_LEASE_INVALID", "模型尚未准入")
            inputs = dict(
                task_id=self.task_id,
                run_id=self.run_id,
                video_path=str(local_path(ref.video_asset.uri)),
                video_sha256=ref.video_asset.sha256,
                intrinsics_path=str(local_path(intrinsics.uri)),
                intrinsics_sha256=intrinsics.sha256,
            )
            request = self.requests.queue(
                task_id=self.task_id,
                run_id=self.run_id,
                server_id=self.manager.server_instance_id,
                model_id="egohand",
                model_revision=self.spec.revision,
                inputs=inputs,
                config=identity,
            )
            row = self.repository.start(
                ref,
                calibration_id,
                intrinsics.sha256,
                fingerprint,
                identity,
                inference_request_id=request,
            )
            if on_reserved:
                on_reserved(row["id"])
            try:
                self.requests.start(request, self.lease.model_instance_id, self.lease.gpu_uuid)
                self.repository.update(row["id"], status="running")
                manifest = self.manager.infer(
                    self.lease.id, request, inputs, timeout=config.wait_timeout_seconds
                )
                result = json.loads(manifest.read_text())
                if (
                    result.get("request_id") != request
                    or result.get("model") != "egohand"
                    or result.get("video_sha256") != ref.video_asset.sha256
                    or result.get("intrinsics_sha256") != intrinsics.sha256
                    or result.get("requested_max_frames") != 0
                    or result["statistics"]["decoded_frames"] != len(times)
                    or result["statistics"]["source_frames"] != len(times)
                ):
                    raise HandPoseError("INVALID_HAND_RESULT", "本地结果与完整视频输入不一致")
                archive = Path(result["result_zip_path"]).resolve()
                if not archive.is_relative_to(manifest.parent.resolve()) or not archive.is_file():
                    raise HandPoseError("INVALID_HAND_RESULT", "本地结果文件路径不合法")
                raw = publish_file(self.settings, archive, "application/zip")
                with TemporaryDirectory(prefix="egoflow-hand-result-") as folder:
                    persisted = Path(folder) / "manifest.json"
                    persisted.write_text(
                        json.dumps(
                            dict(
                                worker_manifest=result,
                                raw_zip_asset_id=str(raw.id),
                            )
                        )
                    )
                    saved = publish_file(self.settings, persisted, "application/json")
                self.requests.complete(request, saved, raw)
            except Exception as exc:
                code = getattr(exc, "code", "LOCAL_INFERENCE_FAILED")
                self.requests.fail(request, code, str(exc))
                self.repository.update(row["id"], status="failed", error_code=code)
                raise
        if row["status"] in {"submitting", "running", "unknown"}:
            request_row = self.requests.get(row["inference_request_id"])
            if request_row["status"] != "succeeded":
                raise HandPoseError("WORKER_INTERRUPTED", "本地推理已中断，请继续任务")
            with verified_open(self.repository.asset(request_row["result_manifest_asset_id"])) as f:
                raw_id = json.load(f)["raw_zip_asset_id"]
            row = self.repository.save_zip(row["id"], self.repository.asset(raw_id))
        raw_asset = self.repository.asset(row["raw_zip_asset_id"])
        with verified_open(raw_asset) as handle:
            pose = normalize_zip(
                handle,
                job_id=row["inference_request_id"],
                intrinsics_sha256=row["intrinsics_sha256"],
                timestamp_us=times,
                end_us=end,
            )
        pose.arrays["source_frame_valid"] = np.asarray(valid, dtype=np.bool_)
        pose.arrays["geometry_valid"] &= pose.arrays["source_frame_valid"][:, None, None]
        with TemporaryDirectory(prefix="egoflow-hand-normal-") as folder:
            path = Path(folder) / "normalized.npz"
            np.savez_compressed(path, **pose.arrays)
            artifact = publish_file(self.settings, path, "application/x-npz")
        normal = self.repository.publish_normalization(
            row["id"], PARSER_VERSION, artifact, pose.metadata
        )
        return {**self.repository.get(row["id"]), "normalization": normal}
