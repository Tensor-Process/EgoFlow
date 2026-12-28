"""Own the workbench gallery watcher without coupling it to HTTP requests."""

import os
import subprocess
import sys
import threading

from egoflow.core.storage_config import LocalStorageConfig


class GalleryWorker:
    def __init__(self, settings: LocalStorageConfig):
        self.settings = settings
        self._process: subprocess.Popen[bytes] | None = None
        self._guard = threading.Lock()
        self._closed = False

    def ensure_running(self) -> None:
        with self._guard:
            if self._closed:
                raise RuntimeError("gallery worker is stopping")
            if self._process is None or self._process.poll() is not None:
                self._process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "egoflow.entrypoints.workers.gallery",
                        "--project-root",
                        str(self.settings.project_root),
                        "--watch",
                        "--parent-pid",
                        str(os.getpid()),
                    ]
                )

    def close(self) -> None:
        with self._guard:
            self._closed = True
            if self._process is not None and self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait(timeout=5)
