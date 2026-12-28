"""生成或检查 Python 契约的 JSON Schema；不会修改数据库或迁移。"""

import argparse
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from egoflow.connectors.contracts import (
    PublishedSourceRevision,
    Source,
    SourceManifest,
    SourceRevisionDraft,
    SourceSpecModel,
)
from egoflow.core.captioning import CaptionManifest, CaptionNormalization, CaptionRequest
from egoflow.core.contracts import (
    Evidence,
    FrameRate,
    SemanticValue,
    TimeBase,
    TimeRange,
    ValidationIssue,
)
from egoflow.datasets.calibration_contracts import (
    CalibrationBindingRequest,
    CalibrationRegistration,
    CameraIntrinsics,
)
from egoflow.datasets.cleaned_contracts import CleanedVideoPage, CleanedVideoRef
from egoflow.datasets.cleaning_task_contracts import (
    CleaningTaskCreate,
    CleaningTaskProgress,
    CleaningTaskView,
)
from egoflow.datasets.contracts import (
    Asset,
    Episode,
    ModalityCapability,
    Recording,
    SourceAssetBinding,
    Stream,
)
from egoflow.datasets.hand_annotation_task_contracts import (
    HandAnnotationTaskCreate,
    HandPoseInputRef,
)
from egoflow.datasets.preview_contracts import (
    Dataset,
    DatasetCreate,
    DatasetDelete,
    DatasetRename,
    DatasetSamplePage,
    DatasetSampleRef,
    DatasetSampleView,
    ThumbnailRenderRequest,
    ThumbnailView,
)
from egoflow.datasets.reading import BatchSummary, FrameRef, Selection, VideoBatch
from egoflow.datasets.semantic_caption_task_contracts import SemanticCaptionTaskCreate
from egoflow.operators.cleaning import CleaningConfig
from egoflow.operators.hand_pose import HandPoseConfig, MotionEligibilityPolicy
from egoflow.operators.quality import QualityConfig

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_DIRECTORY = ROOT / "schemas" / "contracts"
MODELS: tuple[type[BaseModel], ...] = (
    CaptionRequest,
    CaptionManifest,
    CaptionNormalization,
    SemanticCaptionTaskCreate,
    HandAnnotationTaskCreate,
    HandPoseInputRef,
    CleaningTaskCreate,
    CleaningTaskView,
    CleaningTaskProgress,
    Dataset,
    DatasetCreate,
    DatasetDelete,
    DatasetRename,
    DatasetSampleRef,
    DatasetSampleView,
    DatasetSamplePage,
    ThumbnailRenderRequest,
    ThumbnailView,
    CameraIntrinsics,
    CalibrationRegistration,
    CalibrationBindingRequest,
    HandPoseConfig,
    MotionEligibilityPolicy,
    Evidence,
    FrameRate,
    SemanticValue,
    TimeBase,
    TimeRange,
    ValidationIssue,
    QualityConfig,
    CleaningConfig,
    CleanedVideoRef,
    CleanedVideoPage,
    Source,
    Asset,
    SourceAssetBinding,
    Recording,
    Episode,
    Stream,
    ModalityCapability,
    SourceRevisionDraft,
    SourceManifest,
    PublishedSourceRevision,
    Selection,
    FrameRef,
    VideoBatch,
    BatchSummary,
)


def rendered_schemas() -> dict[str, str]:
    """从权威 Python 类型生成稳定文本；跨对象/文件校验不伪装成 JSON Schema。"""
    schemas: dict[str, dict[str, Any]] = {
        model.__name__: model.model_json_schema(mode="validation") for model in MODELS
    }
    schemas["SourceSpec"] = SourceSpecModel.model_json_schema()
    result: dict[str, str] = {}
    for name, schema in schemas.items():
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"urn:egoflow:contracts:0.1:{name}"
        result[f"{name}.json"] = (
            json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true", help="write generated schemas")
    group.add_argument(
        "--check", action="store_true", help="check without modifying files (default)"
    )
    arguments = parser.parse_args()
    generated = rendered_schemas()
    if arguments.write:
        SCHEMA_DIRECTORY.mkdir(parents=True, exist_ok=True)
        for filename, contents in generated.items():
            (SCHEMA_DIRECTORY / filename).write_text(contents, encoding="utf-8")
    else:
        for filename, contents in generated.items():
            path = SCHEMA_DIRECTORY / filename
            if not path.is_file() or path.read_text(encoding="utf-8") != contents:
                raise SystemExit(f"stale/missing {filename}; run make schemas")
    print(f"{len(generated)} contract schemas {'written' if arguments.write else 'verified'}.")


if __name__ == "__main__":
    main()
