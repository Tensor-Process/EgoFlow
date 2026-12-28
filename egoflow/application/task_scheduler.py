"""One in-server task registry; business handlers retain their own repositories."""

import logging
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

from egoflow.application.tasks.contracts import TaskCapacityView
from egoflow.core.task_lifecycle import parse_control_action
from egoflow.core.tasks import TaskControlAction


class TaskHandler(Protocol):
    def create(self, payload: dict[str, Any]) -> dict[str, Any]: ...
    def resume(self, task_id: str) -> dict[str, Any]: ...
    def request_action(self, task_id: str, action: TaskControlAction) -> dict[str, Any]: ...
    def get(self, task_id: str) -> dict[str, Any]: ...
    def page(self, page: int = 1, page_size: int = 10) -> dict[str, Any]: ...
    def capacity(self) -> TaskCapacityView: ...
    def options(self, input_id: str | None = None) -> list[dict[str, Any]]: ...
    def preview(self, version_id: str, snapshot_id: str | None = None) -> dict[str, Any]: ...
    def metadata(self) -> dict[str, Any]: ...
    def begin_shutdown(self) -> None: ...
    def reconcile(self) -> None: ...
    def close(self) -> None: ...


class TaskSchedulerManager:
    def __init__(self, server_instance_id: str):
        self.server_instance_id = server_instance_id
        self._handlers: dict[str, TaskHandler] = {}
        self._handler_locks: dict[str, threading.RLock] = {}
        self._close_lock = threading.Lock()
        self._lock = threading.RLock()
        self._closed = False
        self._stop = threading.Event()
        self._monitor: threading.Thread | None = None

    def register(self, task_type: str, handler: TaskHandler) -> None:
        with self._lock:
            if self._closed or self._monitor is not None:
                raise RuntimeError("register handlers before starting the scheduler")
            if task_type in self._handlers:
                raise ValueError(f"task handler already registered: {task_type}")
            handler.reconcile()
            self._handlers[task_type] = handler
            self._handler_locks[task_type] = threading.RLock()

    def _handler(self, task_type: str) -> TaskHandler:
        if self._closed or self._stop.is_set():
            raise RuntimeError("task scheduler is stopping")
        try:
            return self._handlers[task_type]
        except KeyError:
            raise ValueError(f"unknown task type: {task_type}") from None

    @contextmanager
    def _using_handler(self, task_type: str) -> Iterator[TaskHandler]:
        # Registry access is brief. Slow calls serialize only within their task type.
        with self._lock:
            handler = self._handler(task_type)
            lock = self._handler_locks[task_type]
        with lock:
            with self._lock:
                self._handler(task_type)  # Reject calls queued before shutdown.
            yield handler

    def create_and_start(self, task_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._using_handler(task_type) as handler:
            return handler.create(payload)

    def resume(self, task_type: str, task_id: str) -> dict[str, Any]:
        with self._using_handler(task_type) as handler:
            return handler.resume(task_id)

    def request_action(self, task_type: str, task_id: str, action: str) -> dict[str, Any]:
        try:
            control = parse_control_action(action)
        except ValueError:
            raise ValueError("unknown task action") from None
        with self._using_handler(task_type) as handler:
            return handler.request_action(task_id, control)

    def get(self, task_type: str, task_id: str) -> dict[str, Any]:
        with self._using_handler(task_type) as handler:
            return handler.get(task_id)

    def page(self, task_type: str, page: int = 1, page_size: int = 10) -> dict[str, Any]:
        with self._using_handler(task_type) as handler:
            return handler.page(page, page_size)

    def capacity(self, task_type: str) -> TaskCapacityView:
        with self._using_handler(task_type) as handler:
            return handler.capacity()

    def options(self, task_type: str, input_id: str | None = None) -> list[dict[str, Any]]:
        with self._using_handler(task_type) as handler:
            return handler.options(input_id)

    def preview(
        self, task_type: str, input_id: str, snapshot_id: str | None = None
    ) -> dict[str, Any]:
        with self._using_handler(task_type) as handler:
            return (
                handler.preview(input_id, snapshot_id) if snapshot_id else handler.preview(input_id)
            )

    def metadata(self, task_type: str) -> dict[str, Any]:
        with self._using_handler(task_type) as handler:
            return handler.metadata()

    def start(self) -> None:
        with self._lock:
            if self._closed or self._monitor is not None:
                raise RuntimeError("scheduler already started or closed")
            self._monitor = threading.Thread(
                target=self._watch, daemon=True, name="egoflow-task-scheduler"
            )
            self._monitor.start()

    def _watch(self) -> None:
        while not self._stop.wait(0.5):
            with self._lock:
                handlers = list(self._handlers.items())
            for task_type, handler in handlers:
                lock = self._handler_locks[task_type]
                if not lock.acquire(blocking=False):
                    continue
                try:
                    if self._stop.is_set():
                        return
                    handler.reconcile()
                except Exception:
                    logging.exception("task recovery failed")
                finally:
                    lock.release()

    def begin_shutdown(self) -> None:
        with self._lock:
            self._stop.set()
            handlers = list(self._handlers.items())
        for task_type, handler in handlers:
            with self._handler_locks[task_type]:
                handler.begin_shutdown()

    def close(self) -> None:
        # Serialize concurrent close calls and drain active calls before closing storage.
        with self._close_lock:
            self._stop.set()
            with self._lock:
                if self._closed:
                    return
                self._closed = True
                handlers = list(self._handlers.items())
            errors = []
            for task_type, handler in handlers:
                with self._handler_locks[task_type]:
                    try:
                        handler.begin_shutdown()
                        handler.close()
                    except Exception as exc:
                        errors.append(exc)
            if self._monitor is not None:
                self._monitor.join(timeout=5)
            if errors:
                raise RuntimeError("task handler cleanup failed") from errors[0]
