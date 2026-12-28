"""Profile the real worker using synthetic inputs and publish a measured runtime configuration."""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import threading
from itertools import product
from pathlib import Path
from uuid import uuid4

from egoflow_egocaptioner_worker.artifacts import write_json
from egoflow_egocaptioner_worker.config import source_sha256
from egoflow_egocaptioner_worker.managed_adapter import EgoCaptionerAdapter

from egoflow.core.captioning import CaptionLimits, CaptionRequest, CaptionWorkerConfig


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    root = Path(__file__).resolve().parents[2]
    parser.add_argument("--model-root", type=Path, default=root / "models/egocaptioner")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gpu-index", type=int, default=0)
    parser.add_argument("--max-frames", type=int, default=32)
    parser.add_argument("--max-new-tokens", type=int, default=2048)
    args = parser.parse_args()
    output = args.output.absolute()
    if output.exists():
        parser.error("output already exists; choose a new file to preserve the existing profile")
    model_root = args.model_root.resolve()
    assets_path = root / "deploy/egocaptioner/models.lock.json"
    assets = json.loads(assets_path.read_text())
    config = CaptionWorkerConfig(
        checkpoint=model_root / "checkpoint",
        asset_manifest=assets_path,
        asset_manifest_sha256=hashlib.sha256(assets_path.read_bytes()).hexdigest(),
        worker_source_sha256=source_sha256(),
        cache_directory=model_root / "cache",
        model_revision=assets["source"]["model_revision"],
        upstream_revision=assets["source"]["revision"],
        limits=CaptionLimits(max_frames=args.max_frames, max_new_tokens=args.max_new_tokens),
    )
    import pynvml

    pynvml.nvmlInit()
    device = pynvml.nvmlDeviceGetHandleByIndex(args.gpu_index)
    memory = pynvml.nvmlDeviceGetMemoryInfo(device)
    if memory.total - memory.free > 1024**3:
        raise RuntimeError("GPU is occupied; finish other GPU tasks before standalone profiling")
    os.environ["CUDA_VISIBLE_DEVICES"] = pynvml.nvmlDeviceGetUUID(device)
    directory = model_root / "profiles" / str(uuid4())
    directory.mkdir(parents=True)
    duration = args.max_frames / config.limits.max_fps
    source = directory / "synthetic.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=512x288:rate=8:duration={duration}",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ],
        check=True,
    )
    source_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    peak = [0]
    done = threading.Event()

    def monitor():
        while not done.wait(0.05):
            for process in pynvml.nvmlDeviceGetComputeRunningProcesses(device):
                if process.pid == os.getpid():
                    peak[0] = max(peak[0], process.usedGpuMemory)

    monitor_thread = threading.Thread(target=monitor, daemon=True)
    monitor_thread.start()
    try:
        adapter = EgoCaptionerAdapter()
        adapter.load(config.model_dump(mode="json"), directory / "results")
        manifests = {}
        for language, task in product(("en", "zh-CN"), ("overview", "full", "segments")):
            request = CaptionRequest(
                task_id="profile",
                run_id="profile",
                video_path=source,
                video_sha256=source_hash,
                video_size_bytes=source.stat().st_size,
                range_start_us=0,
                range_end_us=min(2_000_000, int(duration * 1_000_000)),
                task=task,
                language=language,
                generation={"max_new_tokens": min(args.max_new_tokens, 768)},
                sampling={"max_frames": args.max_frames},
            )
            name = f"{task}-{language}"
            result = adapter.infer(name, request.model_dump(mode="json"))
            manifests[name] = str(result)
        # Exercise the combined instruction and segment prompt at the output limit.
        adapter.engine.model.generation_config.min_new_tokens = args.max_new_tokens
        stress_metrics = {}
        for language in ("en", "zh-CN"):
            request = CaptionRequest(
                task_id="profile",
                run_id="stress",
                video_path=source,
                video_sha256=source_hash,
                video_size_bytes=source.stat().st_size,
                range_start_us=0,
                range_end_us=int(duration * 1_000_000),
                task="full",
                language=language,
                sampling={"max_frames": args.max_frames},
                generation={"max_new_tokens": args.max_new_tokens},
            )
            name = f"stress-{language}"
            stress = adapter.infer(name, request.model_dump(mode="json"))
            metrics = json.loads((stress.parent / "metrics.json").read_text())
            evidence = json.loads((stress.parent / "evidence.json").read_text())
            assert metrics["output_tokens"] == args.max_new_tokens
            assert len(evidence["frames"]) == args.max_frames
            stress_metrics[language] = metrics
            manifests[name] = str(stress)
        assert peak[0] > 0
        quantum = 256 * 1024**2
        budget = math.ceil(max(peak[0] * 1.10, peak[0] + 1024**3) / quantum) * quantum
        if budget + 512 * 1024**2 > memory.free:
            raise RuntimeError("measured profile plus safety margin does not fit this GPU")
        report = {
            "status": "passed",
            "profile_sha256": config.profile_sha256,
            "peak_nvml_process_bytes": peak[0],
            "peak_memory_bytes": budget,
            "gpu": pynvml.nvmlDeviceGetName(device),
            "driver": pynvml.nvmlSystemGetDriverVersion(),
            "limits": config.limits.model_dump(),
            "metrics": stress_metrics,
            "manifests": manifests,
            "purpose": (
                "technical/resource validation of synthetic content; "
                "not semantic accuracy evaluation"
            ),
        }
        write_json(directory / "report.json", report)
        output.parent.mkdir(parents=True, exist_ok=True)
        write_json(
            output,
            {
                "python": str(Path(sys.executable).absolute()),
                "peak_memory_bytes": budget,
                "startup_timeout_seconds": 180,
                "worker": config.model_dump(mode="json"),
            },
        )
        print(
            json.dumps(
                {
                    "runtime": str(output),
                    "report": str(directory / "report.json"),
                    "peak_nvml_process_bytes": peak[0],
                    "budget_bytes": budget,
                },
                indent=2,
            )
        )
    finally:
        done.set()
        monitor_thread.join()
        pynvml.nvmlShutdown()


if __name__ == "__main__":
    main()
