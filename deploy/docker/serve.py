"""Start the workbench in the foreground with the same on-demand GPU checks as native."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.directory_picker import DirectoryPicker
from egoflow.entrypoints.http.server import serve
from egoflow.persistence.sqlite import initialize_storage

WORKERS = ("egohand", "egocaptioner")


def configure_workers(prefix: Path, models: Path, profiles: Path, cache: Path) -> None:
    """Keep host profiles read-only and replace host-specific paths with image paths."""
    for name in WORKERS:
        bundled = prefix / "egoflow" / name
        assets = models / name
        manifest = bundled / "models.lock.json"
        target = profiles / f"{name}.json"
        os.environ[f"{name.upper()}_RUNTIME_CONFIG"] = str(target)
        # Check sizes at startup. Workers verify the actual hashes when loading.
        for entry in json.loads(manifest.read_text())["files"]:
            path = assets / entry["path"]
            if not path.is_file() or path.stat().st_size != entry["size"]:
                print(f"Skipping {name}: missing or incomplete {path}", flush=True)
                break
        else:
            template = json.loads((bundled / "local-runtime.example.json").read_text())
            host = assets / "runtime.json"
            profile = json.loads(host.read_text()) if host.is_file() else template
            profile["python"] = str(prefix / name / "bin/python")
            worker = profile["worker"]
            if name == "egohand":
                for key in ("checkpoint", "detector_weights", "soma_assets"):
                    worker[key] = str(assets / template["worker"][key])
            else:
                worker["checkpoint"] = str(assets / "checkpoint")
                worker["asset_manifest"] = str(manifest)
                worker["cache_directory"] = str(cache / name)
            target.write_text(json.dumps(profile))
            print(f"Configured {name}", flush=True)


def main() -> None:
    prefix = Path(__file__).resolve().parents[1]
    settings = LocalStorageConfig(project_root=Path.cwd())
    initialize_storage(settings)
    with TemporaryDirectory(prefix="egoflow-profiles-") as directory:
        configure_workers(prefix, Path("/models"), Path(directory), settings.database_file.parent)
        # Compose publishes this port on the host's loopback interface only.
        serve(
            settings,
            int(os.environ.get("EGOFLOW_PORT", "8765")),
            static_root=Path(__file__).parent / "dist",
            bind_host="0.0.0.0",
            picker_factory=lambda _: DirectoryPicker("web"),
        )


if __name__ == "__main__":
    main()
