"""Execute one fenced run of a persisted hand annotation task."""

import json
import os
import time
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from uuid import UUID

from egoflow.application.hand_annotation.coordination import hand_execution_lock, launch_lock
from egoflow.application.hand_annotation.local_inference import LocalHandPoseInference
from egoflow.application.hand_annotation.timeline import resolve_timeline
from egoflow.connectors.storage.local import verified_open
from egoflow.core.contracts import content_digest
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.hand_annotation_task_contracts import HandPoseInputRef
from egoflow.datasets.task_inputs import HandAnnotationInput
from egoflow.infrastructure.execution_lock import ExecutionLockBusy
from egoflow.operators.hand_pose import HandPoseConfig, HandPoseError
from egoflow.persistence.hand_annotation_tasks import HandAnnotationTaskRepository


class HandAnnotationTaskRunner:
    def __init__(
        self,
        settings: LocalStorageConfig,
        repository: HandAnnotationTaskRepository,
        *,
        open_inference: Callable[[str, str], AbstractContextManager[LocalHandPoseInference]],
        should_stop: Callable[[], bool] | None = None,
    ):
        self.settings = settings
        self.repository = repository
        self.open_inference = open_inference
        self.should_stop = should_stop or (lambda: False)

    def run(self, task_id: str, token: str) -> None:
        """
        从 SQLite 逐条领取样本
        """
        with ExitStack() as execution:
            execution.enter_context(hand_execution_lock(self.settings, task_id))
            self.repository.acknowledge(task_id, token, os.getpid())
            code, detail, item = None, None, None
            try:
                t = self.repository.execution(task_id, token)
                stored = json.loads(t["config_json"])
                if content_digest(stored) != t["config_sha256"]:
                    raise HandPoseError("CONFIG_CHANGED", "标注配置不一致")
                # Older local snapshots also contain unused transport settings. Verify
                # the entire snapshot before reading the fields supported today.
                config = HandPoseConfig.model_validate(
                    {k: stored[k] for k in HandPoseConfig.model_fields if k in stored}
                )
                if self.should_stop():
                    raise HandPoseError("SERVER_RESTARTED", "Web 服务正在退出")
                with self.open_inference(task_id, t["active_run_id"]) as inference:
                    self.repository.checked(task_id, token, inference.prepare(config))
                    while True:
                        if self.should_stop():
                            raise HandPoseError("SERVER_RESTARTED", "Web 服务正在退出")
                        item = self.repository.next_input(task_id, token)
                        if item is None:
                            break
                        self._process(task_id, token, item, config, inference)
                        item = None
            except (Exception, KeyboardInterrupt) as exc:
                code = (
                    "SERVER_RESTARTED"
                    if self.should_stop()
                    else getattr(exc, "code", "EXECUTION_FAILED")
                )
                detail = str(exc)
                if item:
                    self.repository.update_input(
                        task_id,
                        token,
                        item["id"],
                        status="error",
                        error_code=code,
                    )
            # Serialize the execution-lock release and settlement with task admission.
            while True:
                try:
                    with launch_lock(self.settings):
                        execution.close()
                        self.repository.settle(task_id, token, code=code, detail=detail)
                    break
                except ExecutionLockBusy:
                    time.sleep(0.03)

    def _process(
        self,
        task_id: str,
        token: str,
        item: HandAnnotationInput,
        config: HandPoseConfig,
        inference: LocalHandPoseInference,
    ) -> None:
        """
        处理一个视频并保存结果
        """
        timeline, end = resolve_timeline(self.settings, self.repository, item)
        self.repository.update_input(
            task_id, token, item["id"], timeline_asset_id=timeline, duration_us=end
        )
        asset = self.repository.asset(item["video_asset_id"])
        if asset.sha256 != item["video_sha256"]:
            raise HandPoseError("INPUT_CHANGED", "视频内容身份发生变化")
        ref = HandPoseInputRef(
            dataset_item_id=UUID(item["dataset_item_id"]),
            source_revision_id=UUID(item["source_revision_id"]),
            recording_id=UUID(item["recording_id"]),
            video_stream_id=UUID(item["video_stream_id"]),
            video_asset=asset,
            timeline_asset_id=UUID(timeline),
            duration_us=end,
        )
        fingerprint = content_digest(
            dict(
                video_sha256=asset.sha256,
                calibration_id=item["calibration_id"],
                intrinsics_sha256=item["intrinsics_sha256"],
                inference=config.inference_identity,
            )
        )
        before = inference.repository.find_stream(item["video_stream_id"], fingerprint)
        try:
            result = inference.annotate_source(
                ref,
                item["calibration_id"],
                config,
                on_reserved=lambda annotation: self.repository.update_input(
                    task_id, token, item["id"], annotation_id=annotation
                ),
            )
        except Exception:
            existing = inference.repository.find_stream(item["video_stream_id"], fingerprint)
            if existing:
                self.repository.update_input(
                    task_id, token, item["id"], annotation_id=existing["id"]
                )
            raise
        import numpy as np

        with verified_open(inference.repository.asset(result["normalization"]["artifact_id"])) as f:
            with np.load(f, allow_pickle=False) as data:
                has_predictions = bool(data["prediction_present"].any())
        self.repository.update_input(
            task_id,
            token,
            item["id"],
            status="succeeded",
            annotation_id=result["id"],
            normalization_id=result["normalization"]["id"],
            reused=1 if before and before["status"] == "succeeded" else 0,
            error_code=None,
            has_predictions=1 if has_predictions else 0,
        )
