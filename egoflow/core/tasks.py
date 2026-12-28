"""Shared task lifecycle vocabulary and immutable execution identity."""

from dataclasses import dataclass
from typing import Literal

TaskStatus = Literal["running", "paused", "completed", "terminated"]
TaskAction = Literal["details", "pause", "resume", "terminate"]
TaskControlAction = Literal["pause", "terminate"]


@dataclass(frozen=True)
class TaskRun:
    task_id: str
    run_id: str
    worker_token: str | None = None

    def require_worker_token(self) -> str:
        if self.worker_token is None:
            raise ValueError("this execution requires a worker token")
        return self.worker_token
