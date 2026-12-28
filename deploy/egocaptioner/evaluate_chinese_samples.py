"""Run opt-in real GPU smoke cases; semantic accuracy still requires visual review.

Uses a separate development config with current worker identity. It does not publish
a new measured production resource profile or alter runtime.json.
"""

import argparse
import hashlib
import json
import re
import subprocess
from pathlib import Path

import egoflow_egocaptioner_worker
from egoflow_egocaptioner_worker.config import read_config, source_sha256
from egoflow_egocaptioner_worker.managed_adapter import EgoCaptionerAdapter

from egoflow.core.captioning import CaptionRequest
from egoflow.operators.egocaptioner import normalize_caption


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--videos", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    expected = Path(__file__).resolve().parents[2] / "workers/egocaptioner/src"
    imported = Path(egoflow_egocaptioner_worker.__file__).resolve()
    if not imported.is_relative_to(expected):
        raise RuntimeError(
            f"Wrong worker imported: {imported}. Run with PYTHONPATH={expected} "
            "to evaluate the current source prompts."
        )
    import pynvml

    pynvml.nvmlInit()
    try:
        memory = pynvml.nvmlDeviceGetMemoryInfo(pynvml.nvmlDeviceGetHandleByIndex(0))
        if memory.total - memory.free > 1024**3:
            raise RuntimeError("GPU occupied; finish other GPU tasks first")
    finally:
        pynvml.nvmlShutdown()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    config = read_config(args.config).model_copy(update={"worker_source_sha256": source_sha256()})
    (output / "development-config.json").write_text(config.model_dump_json(indent=2))
    (output / "worker-import.txt").write_text(str(imported) + "\n")
    adapter = EgoCaptionerAdapter()
    adapter.load(config.model_dump(mode="json"), output / "artifacts")
    results = []
    for case, filename, seconds, fps in (
        ("pick-6s", "ego_pick_place_01.mp4", 6, 4.0),
        ("wash-8s", "ego_washing_dishes_01.mp4", 8, 4.0),
        ("wash-30s", "ego_washing_dishes_01.mp4", 30, 1.0),
    ):
        video = (args.videos / filename).resolve()
        request = CaptionRequest(
            task_id="chinese-evaluation",
            run_id=case,
            video_path=video,
            video_sha256=hashlib.sha256(video.read_bytes()).hexdigest(),
            video_size_bytes=video.stat().st_size,
            range_start_us=0,
            range_end_us=seconds * 1_000_000,
            language="zh-CN",
            task="full",
            sampling={"target_fps": fps, "max_frames": 32},
            generation={"max_new_tokens": 2048},
        )
        (output / f"{case}-request.json").write_text(request.model_dump_json(indent=2))
        manifest_path = adapter.infer(case, request.model_dump(mode="json"))
        manifest = json.loads(manifest_path.read_text())
        raw = (manifest_path.parent / "raw.txt").read_text()
        row = {
            "case": case,
            "manifest": str(manifest_path),
            "raw": raw,
            "status": manifest["generation_status"],
        }
        cjk = len(re.findall(r"[\u4e00-\u9fff]", raw))
        latin = len(re.findall(r"[A-Za-z]", raw))
        row["language_check"] = {
            "cjk_characters": cjk,
            "latin_letters": latin,
            "chinese_dominant": cjk > latin,
        }
        try:
            parsed = normalize_caption(raw, request, manifest["generation_status"])
            row["normalization"] = parsed.model_dump(mode="json")
            row["uncovered_tail_us"] = (
                request.range_end_us - parsed.segments[-1].source_end_us
                if parsed.segments
                else seconds * 1_000_000
            )
            clips = output / "clips" / case
            clips.mkdir(parents=True)
            for segment in parsed.segments:
                subprocess.run(
                    [
                        "ffmpeg",
                        "-v",
                        "error",
                        "-i",
                        str(video),
                        "-ss",
                        str(segment.source_start_us / 1e6),
                        "-t",
                        str((segment.source_end_us - segment.source_start_us) / 1e6),
                        "-an",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        str(clips / f"{segment.position:02d}.mp4"),
                    ],
                    check=True,
                )
            row["clips"] = str(clips)
        except Exception as exc:
            row["parse_or_export_error"] = str(exc)
        results.append(row)
        (output / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
        print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
