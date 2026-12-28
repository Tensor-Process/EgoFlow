"""Register cameras and inspect or evaluate existing hand annotations."""

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

from egoflow.application.hand_annotation.calibration import register_calibration
from egoflow.application.hand_annotation.motion import evaluate_annotation
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.calibration_contracts import (
    CalibrationBindingRequest,
    CalibrationRegistration,
    CameraIntrinsics,
)
from egoflow.infrastructure.execution_lock import ExecutionLockBusy
from egoflow.operators.hand_pose import HandPoseError, MotionEligibilityPolicy
from egoflow.persistence.calibration import CalibrationRepository
from egoflow.persistence.hand_pose import HandPoseRepository


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    register = commands.add_parser("register-camera")
    register.add_argument("--intrinsics", type=Path, required=True)
    register.add_argument("--evidence", required=True)
    register.add_argument(
        "--verification", choices=("declared", "verified", "estimated"), default="declared"
    )
    bind = commands.add_parser("bind-camera")
    bind.add_argument("--video-stream-id", required=True)
    bind.add_argument("--calibration-id", required=True)
    bind.add_argument("--evidence", required=True)
    bind.add_argument("--supersedes-id")
    commands.add_parser("cameras")
    commands.add_parser("show").add_argument("--annotation-id", required=True)
    evaluate = commands.add_parser("evaluate")
    evaluate.add_argument("--annotation-id", required=True)
    evaluate.add_argument("--policy", type=Path)
    args = parser.parse_args(argv)
    try:
        settings = LocalStorageConfig(project_root=args.project_root)
        result: Any
        if args.action == "register-camera":
            camera = CameraIntrinsics.model_validate_json(args.intrinsics.read_bytes())
            result = register_calibration(
                settings,
                CalibrationRegistration(
                    intrinsics=camera, evidence=args.evidence, verification_state=args.verification
                ),
            )
        elif args.action in {"bind-camera", "cameras"}:
            with closing(CalibrationRepository(settings)) as cameras:
                result = (
                    cameras.list_all()
                    if args.action == "cameras"
                    else cameras.bind(
                        CalibrationBindingRequest(
                            video_stream_id=args.video_stream_id,
                            calibration_id=args.calibration_id,
                            evidence=args.evidence,
                            supersedes_id=args.supersedes_id,
                        )
                    )
                )
        elif args.action == "show":
            with closing(HandPoseRepository(settings)) as repository:
                result = repository.get(args.annotation_id)
        else:
            policy = (
                MotionEligibilityPolicy.model_validate_json(args.policy.read_bytes())
                if args.policy
                else MotionEligibilityPolicy()
            )
            result = evaluate_annotation(settings, args.annotation_id, policy)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (HandPoseError, ExecutionLockBusy, ValueError, KeyError, OSError) as exc:
        print(f"hand-pose: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
