"""Private input snapshots and atomic, hash-addressed result publication."""

import hashlib
import json
import os
from pathlib import Path

from egoflow.core.captioning import CaptionArtifact, CaptionRequest
from egoflow.core.errors import ModelInputError


def sha256(path):
    with Path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def write_json(path, value):
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    atomic_write(path, data.encode())


def atomic_write(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("xb") as target:
        target.write(data)
        target.flush()
        os.fsync(target.fileno())
    temporary.replace(path)
    descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def artifact(path):
    return CaptionArtifact(path=path.name, sha256=sha256(path), size_bytes=path.stat().st_size)


def snapshot(request: CaptionRequest, target: Path, maximum: int):
    if request.video_size_bytes > maximum:
        raise ModelInputError("REQUEST_TOO_LARGE", "video byte limit exceeded")
    digest = hashlib.sha256()
    total = 0
    try:
        with request.video_path.open("rb") as source, target.open("xb") as dest:
            if os.fstat(source.fileno()).st_size != request.video_size_bytes:
                raise ModelInputError("INPUT_CHANGED", "video size changed")
            while data := source.read(8 * 1024**2):
                total += len(data)
                if total > request.video_size_bytes:
                    raise ModelInputError("INPUT_CHANGED", "video size changed")
                digest.update(data)
                dest.write(data)
            dest.flush()
            os.fsync(dest.fileno())
        if total != request.video_size_bytes or digest.hexdigest() != request.video_sha256:
            raise ModelInputError("INPUT_CHANGED", "video SHA-256 changed")
    except OSError as exc:
        raise ModelInputError("INPUT_UNAVAILABLE", "cannot snapshot local video") from exc
