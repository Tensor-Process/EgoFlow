"""Owner-death detection and exclusive runtime ownership for Linux workers."""

import fcntl
import logging
import os
import signal
import threading
from pathlib import Path

logger = logging.getLogger(__name__)


def process_identity(pid):
    try:
        # comm may contain spaces or parentheses: split after its last ')'.
        tail = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if tail[0] == "Z":
            return None
        return tail[19]  # /proc stat field 22: process start time
    except (OSError, IndexError):
        return None


def watch_owner(pid, expected_identity):
    def watch():
        while True:
            if process_identity(pid) != expected_identity:
                # __main__ guarantees this worker is the process-group leader.
                logger.warning("event=owner_exited owner_pid=%s action=kill_worker_group", pid)
                os.killpg(os.getpgrp(), signal.SIGKILL)
            threading.Event().wait(0.25)

    thread = threading.Thread(target=watch, name="owner-watchdog", daemon=True)
    thread.start()


def lock_runtime(directory):
    directory.mkdir(parents=True, exist_ok=True)
    handle = (directory / ".worker.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise RuntimeError("Another worker owns this work_directory") from None
    return handle
