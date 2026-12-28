"""Read profiles and check immutable model assets before CUDA allocation."""

import hashlib
import json
from pathlib import Path

from egoflow.core.captioning import CaptionWorkerConfig
from egoflow.core.contracts import content_digest

from .artifacts import sha256


def source_sha256():
    root = Path(__file__).parent
    files = sorted(
        p
        for p in root.rglob("*")
        if p.is_file()
        and (p.suffix == ".py" or p.relative_to(root).parts[0] in {"upstream", "prompts"})
    )
    return content_digest({str(p.relative_to(root)): sha256(p) for p in files})


def read_config(path):
    path = Path(path).resolve()
    data = json.loads(path.read_text())
    data = data.get("worker", data)
    for key in ("checkpoint", "asset_manifest", "cache_directory"):
        data[key] = str((path.parent / data[key]).resolve())
    return CaptionWorkerConfig.model_validate(data)


def verify_assets(config):
    if source_sha256() != config.worker_source_sha256:
        raise ValueError("MODEL_RUNTIME_CHANGED: worker source")
    if sha256(config.asset_manifest) != config.asset_manifest_sha256:
        raise ValueError("MODEL_ASSET_CHANGED: asset manifest")
    manifest = json.loads(config.asset_manifest.read_text())
    if manifest["source"]["model_revision"] != config.model_revision:
        raise ValueError("MODEL_ASSET_CHANGED: model revision")
    if manifest["source"]["revision"] != config.upstream_revision:
        raise ValueError("MODEL_RUNTIME_CHANGED: code revision")
    for entry in manifest["files"]:
        relative = Path(entry["path"])
        if len(relative.parts) != 2 or relative.parts[0] != "checkpoint":
            raise ValueError("invalid model asset manifest path")
        path = config.checkpoint / relative.name
        if not path.is_file() or path.stat().st_size != entry["size"]:
            raise ValueError(f"MODEL_ASSET_CHANGED: {relative.name}")
        if "sha256" in entry:
            digest = sha256(path)
            expected = entry["sha256"]
        else:
            h = hashlib.sha1(f"blob {entry['size']}\0".encode())
            with path.open("rb") as source:
                for block in iter(lambda: source.read(8 * 1024**2), b""):
                    h.update(block)
            digest, expected = h.hexdigest(), entry["git_blob"]
        if digest != expected:
            raise ValueError(f"MODEL_ASSET_CHANGED: {relative.name}")
    bundled = json.loads((Path(__file__).parent / "upstream/manifest.json").read_text())
    if bundled["revision"] != config.upstream_revision:
        raise ValueError("MODEL_RUNTIME_CHANGED: upstream revision")
