"""EgoFlow ModelManager adapter; reuse the standalone engine without a second RPC layer."""

import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

from .artifacts import publish_result, snapshot, write_json
from .config import WorkerConfig
from .logging_utils import configure_logging, job_logger


class EgoHandAdapter:
    def load(self, config, output):
        import os

        from .engine import EgoHandEngine

        configure_logging("INFO")
        self.output = output
        for key in ("XDG_CACHE_HOME", "HF_HOME", "TORCH_HOME"):
            os.environ.setdefault(key, str(output / "cache" / key.lower()))
        os.environ.update(HF_HUB_OFFLINE="1", PYOPENGL_PLATFORM="egl")
        values = dict(config["worker"])
        for key in ("checkpoint", "detector_weights", "soma_assets"):
            values[key] = Path(values[key])
        values["work_directory"] = output
        self.engine = EgoHandEngine(WorkerConfig(**values))
        self.engine.load()
        for name, expected in config["asset_hashes"].items():
            if self.engine.provenance.get(name) != expected:
                raise ValueError(f"MODEL_ASSET_CHANGED: {name}")
        if self.engine.provenance["upstream_revision"] != config["upstream_revision"]:
            raise ValueError("MODEL_RUNTIME_CHANGED: upstream revision")

    def infer(self, request_id, inputs):
        required = {
            "task_id",
            "run_id",
            "video_path",
            "video_sha256",
            "intrinsics_path",
            "intrinsics_sha256",
        }
        if set(inputs) != required:
            raise ValueError("Invalid EgoHand input fields; full video inference is required")
        for key in ("video_sha256", "intrinsics_sha256"):
            if not re.fullmatch(r"[0-9a-f]{64}", inputs[key]):
                raise ValueError(f"Invalid {key}")
        directory = self.output / request_id
        directory.mkdir()
        request = SimpleNamespace(request_id=request_id, max_frames=0, **inputs)
        for key, name in (("video", "video.mp4"), ("intrinsics", "intrinsics.json")):
            source = Path(inputs[f"{key}_path"])
            if not source.is_absolute():
                raise ValueError("Absolute source paths required")
            snapshot(str(source), inputs[f"{key}_sha256"], directory / name)
        log = job_logger(__name__, request)
        statistics = self.engine.infer(
            request,
            directory,
            lambda phase, done, total: log.info(
                "event=progress phase=%s completed=%s total=%s", phase, done, total
            ),
            threading.Event(),
        )
        manifest, archive = publish_result(directory, request, self.engine.provenance, statistics)
        result = json.loads(Path(manifest).read_text())
        result["result_zip_path"] = archive
        target = directory / "rpc-result.json"
        write_json(target, result)
        return target
