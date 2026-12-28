"""Immutable input snapshots and atomically published job artifacts."""

import hashlib
import json
import shutil
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(8 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value):
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w") as output:
        json.dump(value, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")
        output.flush()
    temporary.replace(path)


def snapshot(source: str, expected_hash: str, destination: Path):
    with Path(source).open("rb") as stream, destination.open("xb") as output:
        shutil.copyfileobj(stream, output, 1024 * 1024)
    if sha256(destination) != expected_hash:
        destination.unlink()
        raise ValueError(f"INPUT_CHANGED: {source}")


def publish_result(directory: Path, request, provenance, statistics):
    output = directory / "output"
    for name in ("left_results.npz", "right_results.npz", "perf.json"):
        path = output / "video" / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f"INVALID_RESULT: missing {name}")
    files = []
    for path in sorted(output.rglob("*")):
        if path.is_file():
            files.append(
                {
                    "path": path.relative_to(output).as_posix(),
                    "size": path.stat().st_size,
                    "sha256": sha256(path),
                }
            )
    manifest = {
        "schema": "egoflow.egohand-worker-result/1",
        "request_id": request.request_id,
        "job_id": request.request_id,
        "task_id": request.task_id,
        "run_id": request.run_id,
        "model": "egohand",
        "video_sha256": request.video_sha256,
        "intrinsics_sha256": request.intrinsics_sha256,
        "requested_max_frames": request.max_frames,
        "provenance": provenance,
        "statistics": statistics,
        "files": files,
        "visualization": False,
    }
    temporary = directory / "result.zip.part"
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
        for item in files:
            archive.write(output / item["path"], item["path"])
        archive.write(directory / "intrinsics.json", "intrinsics.json")
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    temporary.replace(directory / "result.zip")
    # The manifest is the completion marker, written only after the ZIP is closed.
    write_json(directory / "manifest.json", manifest)
    return str(directory / "manifest.json"), str(directory / "result.zip")
