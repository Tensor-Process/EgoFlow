"""Validated local configuration; relative paths are relative to the JSON file."""

import json
from dataclasses import dataclass, fields
from pathlib import Path

SOMA_FILES = (
    "SOMAHand.npz",
    "SOMA_neutral.npz",
    "SOMA_template_rig.usda",
    "SOMA_procedural_transforms.json",
    "MHR/mhr_model_lod1.pt",
    "MHR/base_body_lod1.obj",
    "MHR/SOMA_wrap_lod1.obj",
)


@dataclass(frozen=True)
class WorkerConfig:
    checkpoint: Path
    detector_weights: Path
    soma_assets: Path
    work_directory: Path
    device: str = "cuda:0"
    dtype: str = "float16"
    pose_batch_size: int = 8
    detector_batch_size: int = 4
    decode_batch_frames: int = 16
    max_video_frames: int = 10000
    max_result_bytes: int = 512 * 1024 * 1024
    queue_capacity: int = 2

    def __post_init__(self):
        if self.dtype not in {"float16", "float32", "bfloat16"}:
            raise ValueError("Unsupported dtype")
        if not self.device.startswith("cuda:") or not self.device[5:].isdigit():
            raise ValueError("Worker requires an explicit CUDA device, e.g. cuda:0")
        for key in (
            "pose_batch_size",
            "detector_batch_size",
            "decode_batch_frames",
            "max_video_frames",
            "max_result_bytes",
            "queue_capacity",
        ):
            value = getattr(self, key)
            if type(value) is not int or value <= 0:
                raise ValueError(f"{key} must be a positive integer")
        for key in ("checkpoint", "detector_weights", "soma_assets", "work_directory"):
            if not getattr(self, key).is_absolute():
                raise ValueError(f"{key} must be absolute")

    @classmethod
    def read(cls, path: Path):
        path = path.resolve()
        value = json.loads(path.read_text())
        unknown = set(value) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError(f"Unknown configuration keys: {sorted(unknown)}")
        for key in ("checkpoint", "detector_weights", "soma_assets", "work_directory"):
            value[key] = (path.parent / Path(value[key]).expanduser()).resolve()
        return cls(**value)

    def check_assets(self):
        for path in (
            self.checkpoint,
            self.detector_weights,
            *(self.soma_assets / name for name in SOMA_FILES),
        ):
            if not path.is_file() or not path.stat().st_size:
                raise ValueError(f"Required local asset missing or empty: {path}")
