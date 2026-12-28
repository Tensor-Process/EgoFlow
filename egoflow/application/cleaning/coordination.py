"""One OS lock domain for legacy batches and version-based cleaning tasks."""

import fcntl
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager

from egoflow.core.storage_config import LocalStorageConfig


@contextmanager
def cleaning_lock(settings: LocalStorageConfig, suffix: str, timeout: float = 0) -> Iterator[None]:
    with settings.database_file.with_suffix(suffix).open("a+b") as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeError("another cleaning worker is active") from exc
                time.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def launch_lock(
    settings: LocalStorageConfig, *, timeout: float = 0
) -> AbstractContextManager[None]:
    return cleaning_lock(settings, ".cleaning-launch.lock", timeout)


def worker_lock(settings: LocalStorageConfig) -> AbstractContextManager[None]:
    return cleaning_lock(settings, ".cleaning.lock")


def worker_active(settings: LocalStorageConfig) -> bool:
    try:
        with worker_lock(settings):
            return False
    except RuntimeError:
        return True
