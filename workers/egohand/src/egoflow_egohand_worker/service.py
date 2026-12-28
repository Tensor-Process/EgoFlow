"""Bounded single-engine execution with independent, responsive RPC handlers."""

import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import grpc

from .artifacts import publish_result, snapshot, write_json
from .logging_utils import job_logger
from .protocol import model_worker_pb2 as pb
from .protocol import model_worker_pb2_grpc as rpc
from .video_pipeline import Cancelled, check_cancel

TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED"}
logger = logging.getLogger(__name__)


class RequestError(ValueError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(detail)


@dataclass
class Job:
    request: pb.VideoRequest
    digest: str
    directory: Path
    status: pb.JobStatus
    cancel: threading.Event = field(default_factory=threading.Event)


class WorkerRuntime:
    def __init__(self, config, engine, instance_id):
        self.config, self.engine, self.instance_id = config, engine, instance_id
        self.changed = threading.Condition(threading.RLock())
        self.stop = threading.Event()
        self.pending = deque()
        self.jobs = {}
        self.state, self.error, self.load_count = "LOADING", "", 0
        config.work_directory.mkdir(parents=True, exist_ok=True)
        self._recover()
        self.executor = threading.Thread(target=self._execute, name="gpu-executor", daemon=True)

    def _recover(self):
        # A restart never reruns an uncertain operation under the same request ID.
        from google.protobuf.json_format import ParseDict

        for path in self.config.work_directory.glob("*/status.json"):
            value = json.loads(path.read_text())
            request = ParseDict(value["request"], pb.VideoRequest())
            status = ParseDict(value["status"], pb.JobStatus())
            job = Job(request, value["digest"], path.parent, status)
            if status.state not in TERMINAL:
                status.state, status.error_code = "FAILED", "WORKER_INTERRUPTED"
                status.error_detail = "Previous worker exited; retry with a new request ID"
                status.phase, status.revision = "finished", status.revision + 1
                status.manifest_path = status.result_zip_path = ""
                self._save(job)
                job_logger(__name__, request).warning("event=job_recovered_as_interrupted")
            elif status.state == "SUCCEEDED" and not all(
                p and Path(p).is_file() for p in (status.manifest_path, status.result_zip_path)
            ):
                raise ValueError(f"Previously published job artifacts are missing: {path}")
            self.jobs[request.request_id] = job

    @staticmethod
    def _save(job):
        from google.protobuf.json_format import MessageToDict

        write_json(
            job.directory / "status.json",
            {
                "digest": job.digest,
                "request": MessageToDict(job.request, preserving_proto_field_name=True),
                "status": MessageToDict(job.status, preserving_proto_field_name=True),
            },
        )

    def start(self):
        self.executor.start()

    def worker_status(self):
        with self.changed:
            return pb.WorkerStatus(
                instance_id=self.instance_id,
                state=self.state,
                pid=os.getpid(),
                model_load_count=self.load_count,
                error=self.error,
                queue_depth=sum(j.status.state not in TERMINAL for j in self.jobs.values()),
                device=self.config.device,
                runtime_revision="16969caada63cc8673f8adb25e77ac1d56cd410b",
            )

    def _lookup(self, request_id):
        if request_id not in self.jobs:
            raise RequestError(grpc.StatusCode.NOT_FOUND, "Unknown request ID")
        return self.jobs[request_id]

    def get(self, request_id):
        with self.changed:
            return pb.JobStatus.FromString(self._lookup(request_id).status.SerializeToString())

    def submit(self, request):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}", request.request_id):
            raise RequestError(grpc.StatusCode.INVALID_ARGUMENT, "Invalid request_id")
        if not request.task_id or not request.run_id:
            raise RequestError(grpc.StatusCode.INVALID_ARGUMENT, "task_id and run_id are required")
        for path, digest in (
            (request.video_path, request.video_sha256),
            (request.intrinsics_path, request.intrinsics_sha256),
        ):
            if not Path(path).is_absolute() or not Path(path).is_file():
                raise RequestError(grpc.StatusCode.INVALID_ARGUMENT, "Input must be a local file")
            if not re.fullmatch("[a-f0-9]{64}", digest):
                raise RequestError(grpc.StatusCode.INVALID_ARGUMENT, "SHA-256 is required")
        if request.max_frames > self.config.max_video_frames:
            raise RequestError(grpc.StatusCode.INVALID_ARGUMENT, "max_frames exceeds worker limit")
        payload = request.SerializeToString(deterministic=True)
        digest = hashlib.sha256(payload).hexdigest()
        with self.changed:
            if request.request_id in self.jobs:
                job = self.jobs[request.request_id]
                if job.digest != digest:
                    raise RequestError(grpc.StatusCode.ALREADY_EXISTS, "IDEMPOTENCY_CONFLICT")
                job_logger(__name__, request).debug(
                    "event=duplicate_request state=%s", job.status.state
                )
                return self.get(request.request_id)
            if self.state != "READY":
                raise RequestError(grpc.StatusCode.FAILED_PRECONDITION, f"Worker is {self.state}")
            if (
                sum(j.status.state not in TERMINAL for j in self.jobs.values())
                >= self.config.queue_capacity
            ):
                raise RequestError(grpc.StatusCode.RESOURCE_EXHAUSTED, "Inference queue is full")
            directory = (
                self.config.work_directory / hashlib.sha256(request.request_id.encode()).hexdigest()
            )
            if directory.exists():
                raise RequestError(
                    grpc.StatusCode.FAILED_PRECONDITION,
                    "Uncommitted job directory exists; retry with a new request ID",
                )
            directory.mkdir()
            job = Job(
                pb.VideoRequest.FromString(payload),
                digest,
                directory,
                pb.JobStatus(
                    request_id=request.request_id, state="QUEUED", phase="queued", revision=1
                ),
            )
            self._save(job)
            self.jobs[request.request_id] = job
            self.pending.append(job)
            job_logger(__name__, request).info(
                "event=job_accepted instance_id=%s pending=%s",
                self.instance_id,
                len(self.pending),
            )
            self.changed.notify_all()
            return self.get(request.request_id)

    def cancel(self, request_id):
        with self.changed:
            job = self._lookup(request_id)
            if job.status.state in TERMINAL:
                return self.get(request_id)
            if job.status.phase == "publishing":
                raise RequestError(
                    grpc.StatusCode.FAILED_PRECONDITION, "Result publication in progress"
                )
            job.cancel.set()
            job_logger(__name__, job.request).info(
                "event=cancel_requested state=%s phase=%s",
                job.status.state,
                job.status.phase,
            )
            if job.status.state == "QUEUED":
                if job in self.pending:
                    self.pending.remove(job)
                self._update(job, state="CANCELLED", phase="finished", error_code="USER_CANCELLED")
            return self.get(request_id)

    def shutdown(self):
        with self.changed:
            if self.state != "STOPPING":
                logger.info(
                    "event=shutdown_requested instance_id=%s active_jobs=%s",
                    self.instance_id,
                    sum(j.status.state not in TERMINAL for j in self.jobs.values()),
                )
            self.state = "STOPPING"
            self.stop.set()
            for job in self.jobs.values():
                if job.status.state not in TERMINAL:
                    job.cancel.set()
            self.changed.notify_all()

    def _update(self, job, **values):
        with self.changed:
            previous_state, previous_phase = job.status.state, job.status.phase
            for name, value in values.items():
                setattr(job.status, name, value)
            job.status.revision += 1
            self._save(job)
            log = job_logger(__name__, job.request)
            if previous_state != job.status.state or previous_phase != job.status.phase:
                log.info(
                    "event=job_state state=%s phase=%s frames=%s/%s error_code=%s",
                    job.status.state,
                    job.status.phase,
                    job.status.completed_frames,
                    job.status.total_frames,
                    job.status.error_code or "-",
                )
            else:
                log.debug(
                    "event=batch_progress phase=%s frames=%s/%s",
                    job.status.phase,
                    job.status.completed_frames,
                    job.status.total_frames,
                )
            self.changed.notify_all()

    def _execute(self):
        try:
            self.engine.load()
            with self.changed:
                self.load_count = 1
                if self.stop.is_set():
                    return
                self.state = "READY"
                logger.info(
                    "event=worker_ready instance_id=%s model_load_count=1", self.instance_id
                )
                self.changed.notify_all()
        except Exception as exc:
            logger.exception("event=model_load_failed instance_id=%s", self.instance_id)
            with self.changed:
                self.state, self.error = "FAILED", f"{type(exc).__name__}: {exc}"
                self.stop.set()
                self.changed.notify_all()
            return
        while not self.stop.is_set():
            with self.changed:
                self.changed.wait_for(lambda: self.pending or self.stop.is_set(), timeout=0.2)
                if self.stop.is_set():
                    return
                if not self.pending:
                    continue
                job = self.pending.popleft()
            if job.status.state in TERMINAL:
                continue
            started = time.monotonic()
            log = job_logger(__name__, job.request)
            try:
                check_cancel(job.cancel)
                self._update(job, state="RUNNING", phase="snapshotting")
                snapshot(
                    job.request.video_path, job.request.video_sha256, job.directory / "video.mp4"
                )
                snapshot(
                    job.request.intrinsics_path,
                    job.request.intrinsics_sha256,
                    job.directory / "intrinsics.json",
                )
                statistics = self.engine.infer(
                    job.request,
                    job.directory,
                    lambda phase, done, total, job=job: self._update(
                        job,
                        phase=phase,
                        completed_frames=done,
                        total_frames=total,
                    ),
                    job.cancel,
                )
                with self.changed:
                    check_cancel(job.cancel)
                    self._update(job, phase="publishing")
                manifest, archive = publish_result(
                    job.directory,
                    job.request,
                    self.engine.provenance,
                    statistics,
                )
                self._update(
                    job,
                    state="SUCCEEDED",
                    phase="finished",
                    manifest_path=manifest,
                    result_zip_path=archive,
                )
                log.info(
                    "event=job_completed elapsed_seconds=%.3f manifest=%s result_zip=%s",
                    time.monotonic() - started,
                    manifest,
                    archive,
                )
            except Cancelled as exc:
                log.info("event=job_cancelled elapsed_seconds=%.3f", time.monotonic() - started)
                self._update(
                    job,
                    state="CANCELLED",
                    phase="finished",
                    error_code="USER_CANCELLED",
                    error_detail=str(exc),
                )
            except Exception as exc:
                log.exception(
                    "event=inference_failed elapsed_seconds=%.3f", time.monotonic() - started
                )
                fatal = "out of memory" in str(exc).lower() or "cuda error" in str(exc).lower()
                reason = str(exc).split(":", 1)[0]
                code = reason if re.fullmatch("[A-Z][A-Z_]{2,60}", reason) else "INFERENCE_FAILED"
                self._update(
                    job,
                    state="FAILED",
                    phase="finished",
                    error_code="GPU_RUNTIME_ERROR" if fatal else code,
                    error_detail=f"{type(exc).__name__}: {exc}",
                )
                if fatal:
                    with self.changed:
                        self.state, self.error = "FAILED", str(exc)
                        for waiting in self.jobs.values():
                            if waiting.status.state not in TERMINAL:
                                self._update(
                                    waiting,
                                    state="FAILED",
                                    phase="finished",
                                    error_code="GPU_RUNTIME_ERROR",
                                    error_detail="Worker is unhealthy",
                                )
                    self.stop.set()


class WorkerService(rpc.ModelWorkerServicer):
    def __init__(self, runtime):
        self.runtime = runtime

    def _call(self, context, method, *args):
        try:
            return method(*args)
        except RequestError as exc:
            logger.warning(
                "event=rpc_rejected method=%s code=%s detail=%s",
                method.__name__,
                exc.code.name,
                exc,
            )
            context.abort(exc.code, str(exc))

    def GetStatus(self, request, context):
        return self.runtime.worker_status()

    def SubmitVideo(self, request, context):
        return self._call(context, self.runtime.submit, request)

    def GetJob(self, request, context):
        return self._call(context, self.runtime.get, request.request_id)

    def CancelJob(self, request, context):
        return self._call(context, self.runtime.cancel, request.request_id)

    def WatchJob(self, request, context):
        revision = -1
        while context.is_active():
            # Never hold the runtime lock across a potentially backpressured yield.
            with self.runtime.changed:
                status = self._call(context, self.runtime.get, request.request_id)
                if status.revision == revision:
                    if self.runtime.stop.is_set():
                        return
                    self.runtime.changed.wait(timeout=0.5)
                    continue
            yield status
            revision = status.revision
            if status.state in TERMINAL:
                return

    def Shutdown(self, request, context):
        self.runtime.shutdown()
        return self.runtime.worker_status()
