"""Evaluate an existing hand annotation against a motion supervision policy."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from egoflow.connectors.storage.local import verified_open
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.infrastructure.execution_lock import execution_lock
from egoflow.operators.hand_pose import (
    LEGACY_PARSER_VERSION,
    PARSER_VERSION,
    HandPoseError,
    MotionEligibilityPolicy,
    evaluate_motion,
)
from egoflow.persistence.annotation_assets import publish_file
from egoflow.persistence.calibration import CalibrationRepository
from egoflow.persistence.hand_pose import HandPoseRepository


def evaluate_annotation(
    settings: LocalStorageConfig, annotation_id: str, policy: MotionEligibilityPolicy
) -> dict[str, Any]:
    import numpy as np

    with (
        execution_lock(settings, resource="hand-pose"),
        closing(HandPoseRepository(settings)) as repository,
    ):
        row = repository.get(annotation_id)
        normal = repository.normalization(annotation_id, PARSER_VERSION)
        if normal is None:
            normal = repository.normalization(annotation_id, LEGACY_PARSER_VERSION)
        if normal is None:
            raise HandPoseError("NORMALIZATION_MISSING", "normalize the hand result first")
        cached = repository.evaluation(normal["id"], policy.fingerprint)
        if cached:
            return cached
        with closing(CalibrationRepository(settings)) as cameras:
            calibration = cameras.get(row["calibration_id"])
        asset = repository.asset(normal["artifact_id"])
        with verified_open(asset) as handle, np.load(handle, allow_pickle=False) as data:
            arrays = {key: data[key] for key in data.files}
        summary, derived = evaluate_motion(
            arrays,
            policy,
            verified_calibration=(calibration["verification_state"] == "verified"),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / "supervision.npz"
            np.savez_compressed(path, **derived)
            published = publish_file(settings, path, "application/x-npz")
        return repository.publish_evaluation(
            normal["id"], policy.fingerprint, policy.model_dump(mode="json"), published, summary
        )
