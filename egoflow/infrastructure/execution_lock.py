"""Database-scoped file locks shared by local executors."""

import fcntl
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager

from egoflow.core.storage_config import LocalStorageConfig


class ExecutionLockBusy(RuntimeError):
    code = "WORKER_BUSY"


@contextmanager
def execution_lock(
    settings: LocalStorageConfig, *, resource: str, job_id: str | None = None
) -> Iterator[None]:
    """File locks survive server restarts and are released when their owner exits."""
    lock_path = settings.database_file.with_suffix(f".{resource}.lock")
    with lock_path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ExecutionLockBusy(f"another {resource} executor is active") from None
        try:
            handle.seek(0)
            handle.truncate()
            json.dump({"job_id": job_id, "pid": os.getpid()}, handle)
            handle.flush()
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
