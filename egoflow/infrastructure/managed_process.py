"""Server-owned process groups with a pipe that detects even SIGKILL of the owner."""

import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import IO


def _group_alive(pgid: int) -> bool:
    for path in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = path.read_text().rsplit(")", 1)[1].split()
            if fields[0] != "Z" and int(fields[2]) == pgid:
                return True
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            continue
    return False


class ManagedProcess:
    def __init__(self, process: subprocess.Popen[bytes], owner_fd: int):
        self.process = process
        self._owner_fd = owner_fd
        self._lock = threading.Lock()

    @property
    def pid(self) -> int:
        return self.process.pid

    def poll(self) -> int | None:
        return self.process.poll()

    def stop(self, timeout: float = 2) -> None:
        """Terminate the entire owned group; never settle SQL before this returns."""
        with self._lock:
            if self._owner_fd < 0:
                return
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                pass
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.process.wait(timeout=5)
            deadline = time.monotonic() + 5
            while _group_alive(self.pid):
                if time.monotonic() >= deadline:
                    raise RuntimeError("owned process group did not exit")
                time.sleep(0.02)
            os.close(self._owner_fd)
            self._owner_fd = -1


class ProcessSupervisor:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._children: list[ManagedProcess] = []
        self._closed = False

    def spawn(
        self,
        command: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        log: IO[bytes] | None = None,
    ) -> ManagedProcess:
        with self._lock:
            if self._closed:
                raise RuntimeError("server process supervisor is closed")
            read_fd, write_fd = os.pipe()
            try:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-m",
                        "egoflow.entrypoints.workers.managed_process",
                        "--owner-fd",
                        str(read_fd),
                        "--",
                        *command,
                    ],
                    cwd=cwd,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log if log is not None else subprocess.DEVNULL,
                    stderr=subprocess.STDOUT,
                    pass_fds=(read_fd,),
                    start_new_session=True,
                )
            except BaseException:
                os.close(write_fd)
                raise
            finally:
                os.close(read_fd)
            child = ManagedProcess(process, write_fd)
            self._children.append(child)
            return child

    def reap(self) -> None:
        with self._lock:
            dead = [c for c in self._children if c.poll() is not None]
            for child in dead:
                child.stop()
                self._children.remove(child)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            children = self._children[:]
        errors = []
        for child in children:
            try:
                child.stop()
            except Exception as exc:
                errors.append(exc)
        with self._lock:
            self._children[:] = [c for c in children if c._owner_fd >= 0]
        if errors:
            raise RuntimeError("server child cleanup failed") from errors[0]
