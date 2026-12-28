"""Start local cleaning processes using the current Python installation."""

import subprocess
import sys
import time
from collections.abc import Callable

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.infrastructure.managed_process import ManagedProcess, ProcessSupervisor

_children: list[subprocess.Popen[bytes]] = []


class CleaningWorkerStartError(RuntimeError):
    """The attempt failed to start and its child, if any, has exited."""


def start_cleaning_worker(
    settings: LocalStorageConfig,
    task_id: str,
    token: str,
    *,
    acknowledged: Callable[[], bool],
    supervisor: ProcessSupervisor | None = None,
) -> ManagedProcess | None:
    """Wait for the child to take ownership of the task, then return to the caller."""
    process: subprocess.Popen[bytes] | ManagedProcess | None = None
    try:
        command = [
            sys.executable,
            "-m",
            "egoflow.entrypoints.workers.cleaning_task",
            "--project-root",
            str(settings.project_root),
            "--database-path",
            str(settings.database_file),
            "--asset-directory",
            str(settings.assets_directory),
            "--busy-timeout-ms",
            str(settings.busy_timeout_ms),
            "--task-id",
            task_id,
            "--worker-token",
            token,
        ]
        if supervisor is not None:
            with settings.database_file.with_suffix(".cleaning-worker.log").open("ab") as log:
                process = supervisor.spawn(command, log=log)
        else:
            process = subprocess.Popen(command)
        # A process handle is local to its launcher. Cross-process exclusion uses file locks.
        if isinstance(process, subprocess.Popen):
            _children[:] = [child for child in _children if child.poll() is None]
            _children.append(process)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if acknowledged():
                return process if isinstance(process, ManagedProcess) else None
            if process.poll() is not None:
                raise RuntimeError("cleaning worker exited before acknowledgement")
            time.sleep(0.03)
        raise RuntimeError("cleaning worker acknowledgement timed out")
    except (OSError, RuntimeError) as exc:
        if process and process.poll() is None:
            if isinstance(process, ManagedProcess):
                process.stop()
            else:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        raise CleaningWorkerStartError(str(exc)) from exc
