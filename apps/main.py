"""Start the local EgoFlow workbench on 127.0.0.1."""

import argparse
from pathlib import Path

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.entrypoints.directory_picker import create_directory_picker
from egoflow.entrypoints.http.server import serve as run_server
from egoflow.entrypoints.http.static import STATIC_FILES as STATIC_FILES

STATIC = Path(__file__).parent / "web" / "dist"


def serve(settings: LocalStorageConfig, port: int) -> None:
    """Keep the source-checkout entry point and its injectable desktop picker."""
    run_server(settings, port, static_root=STATIC, picker_factory=create_directory_picker)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    serve(LocalStorageConfig(project_root=args.project_root), args.port)


if __name__ == "__main__":
    main()
