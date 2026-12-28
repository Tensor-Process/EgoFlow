"""Partition overlapping caption windows, render real clips and commit fenced lineage."""

import os
import subprocess
from contextlib import closing
from pathlib import PurePosixPath
from typing import Any

from egoflow.application.semantic_caption.clip_layers import inherit, prepare
from egoflow.connectors.contracts import RawVideoSpec
from egoflow.connectors.sources.local import ADAPTER_VERSION, inspect_source, validate_source
from egoflow.connectors.storage.local import local_path, verified_open
from egoflow.datasets.annotations.model import MISSING_CAPTION_EN, MISSING_CAPTION_ZH
from egoflow.datasets.catalog import SourceCatalog
from egoflow.datasets.contracts import Asset
from egoflow.datasets.previews import VideoPreviews
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository
from egoflow.persistence.semantic_caption_tasks.inheritance import parent_for


def partition(windows: list[dict[str, Any]], duration: int, language: str) -> list[dict[str, Any]]:
    """Assign each overlap to its midpoint; fill every uncovered interval explicitly."""
    result: list[dict[str, Any]] = []
    missing = MISSING_CAPTION_ZH if language == "zh-CN" else MISSING_CAPTION_EN
    ordered = sorted(windows, key=lambda w: w["input"]["range_start_us"])
    for i, window in enumerate(ordered):
        request = window["input"]
        start = (
            0
            if i == 0
            else (request["range_start_us"] + ordered[i - 1]["input"]["range_end_us"]) // 2
        )
        end = (
            duration
            if i == len(ordered) - 1
            else (request["range_end_us"] + ordered[i + 1]["input"]["range_start_us"]) // 2
        )
        cursor = start
        for segment in sorted(window["result"]["segments"], key=lambda s: s["source_start_us"]):
            a, b = max(cursor, segment["source_start_us"]), min(end, segment["source_end_us"])
            if b <= a:
                continue
            if a > cursor:
                result.append(
                    dict(
                        start_us=cursor,
                        end_us=a,
                        description=missing,
                        needs_review=True,
                        normalization_id=window["normalization_id"],
                    )
                )
            result.append(
                dict(
                    start_us=a,
                    end_us=b,
                    description=segment["description"],
                    needs_review=bool(window["result"].get("issues")),
                    normalization_id=window["normalization_id"],
                )
            )
            cursor = b
        if cursor < end:
            result.append(
                dict(
                    start_us=cursor,
                    end_us=end,
                    description=missing,
                    needs_review=True,
                    normalization_id=window["normalization_id"],
                )
            )
    return result


def export_ready(repository: SemanticCaptionTaskRepository, task: str, run: str) -> None:
    for windows in repository.ready_samples(task):
        _export_sample(repository, task, run, windows)


def _export_sample(
    repository: SemanticCaptionTaskRepository, task: str, run: str, windows: list[dict[str, Any]]
) -> None:
    source = windows[0]["source"]
    item = source["input_item_id"]
    settings = repository.settings
    directory = settings.assets_directory / "caption-clips" / task / item
    directory.mkdir(parents=True, exist_ok=True)
    parts = partition(windows, source["duration_us"], windows[0]["input"]["language"])
    prefix = PurePosixPath(source["sample_name"])
    if prefix.suffix.lower() in (".mp4", ".mov", ".mkv", ".avi", ".webm"):
        prefix = prefix.with_suffix("")
    asset = Asset.model_validate(source["video_asset"])
    parent = parent_for(repository.engine, task, item)
    aligned = prepare(parent) if parent else None
    if parent and parent.video.id != asset.id:
        raise ValueError("切片视频与任务输入快照不匹配")
    with verified_open(asset):
        pass
    for index, part in enumerate(parts, 1):
        # Output paths use the immutable sample ID directory, never a user supplied path.
        filename = f"{prefix.name}_{index:06d}.mp4"
        path = directory / filename
        temporary = directory / (filename + ".tmp.mp4")
        if not path.exists():
            try:
                start, end = part["start_us"], part["end_us"]
                timing = ["-ss", str(start / 1e6), "-t", str((end - start) / 1e6)]
                if aligned:
                    # Explicit presentation-frame bounds and passthrough timestamps
                    # avoid FFmpeg's CFR duplication/drop at fractional cuts.
                    frames = aligned.interval(start, end)
                    trim = f"trim=start_frame={frames.start}:end_frame={frames.stop}"
                    timing = [
                        "-vf",
                        f"{trim},setpts=PTS-STARTPTS",
                        "-vsync",
                        "0",
                        "-enc_time_base:v",
                        "-1",
                        "-af",
                        f"atrim=start={start / 1e6}:end={end / 1e6},asetpts=PTS-STARTPTS",
                    ]
                subprocess.run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-y",
                        *(["-noautorotate"] if aligned else []),
                        "-i",
                        str(local_path(asset.uri)),
                        *timing,
                        "-map",
                        "0:v:0",
                        "-map",
                        "0:a?",
                        "-c:a",
                        "aac",
                        "-c:v",
                        "libx264",
                        "-pix_fmt",
                        "yuv420p",
                        "-movflags",
                        "+faststart",
                        str(temporary),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=600,
                )
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        part["sample_name"] = (
            str(prefix.parent / filename) if str(prefix.parent) != "." else filename
        )
        part["path"] = path
    # Per-file catalog imports are idempotent; successful prefixes survive an interrupted export.
    with closing(SourceCatalog(settings)) as catalog, closing(VideoPreviews(settings)) as previews:
        for part in parts:
            manifest = validate_source(
                inspect_source(
                    RawVideoSpec(uri=part["path"].as_uri(), adapter_version=ADAPTER_VERSION)
                )
            )
            manifest = manifest.model_copy(
                update={
                    "assets": tuple(a.model_copy(update={"managed": True}) for a in manifest.assets)
                }
            )
            published = catalog.publish(manifest, actor="local:semantic-clips").manifest
            stream = next(s for s in published.streams if s.modality == "rgb")
            previews.ensure_original(str(stream.id))
            part.update(
                source_revision_id=str(published.id),
                recording_id=str(stream.recording_id),
                video_stream_id=str(stream.id),
                video_asset_id=str(stream.asset_id),
            )
            if aligned:
                part["layers"] = inherit(repository, aligned, part)
    repository.commit_clips(task, run, item, parts)
