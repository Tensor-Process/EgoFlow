"""In-server model admission, task leases and owned inference process lifetime."""

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from egoflow.infrastructure.gpu import GpuMemory, NvmlGpuProbe
from egoflow.infrastructure.managed_process import ProcessSupervisor


class ModelRuntimeError(RuntimeError):
    def __init__(self, code: str, message: str):
        self.code = code
        self.worker_code: str | None = None
        super().__init__(message)


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    revision: str
    python: Path
    adapter: str
    peak_memory_bytes: int
    config_json: str = "{}"
    startup_timeout_seconds: float = 120

    def __post_init__(self) -> None:
        if not self.model_id or not self.revision or ":" not in self.adapter:
            raise ValueError("model identity and adapter are required")
        if not self.python.is_absolute() or self.peak_memory_bytes <= 0:
            raise ValueError("absolute Python path and measured positive memory budget required")
        if not 0 < self.startup_timeout_seconds <= 600:
            raise ValueError("startup timeout must be in (0,600]")
        if not isinstance(json.loads(self.config_json), dict):
            raise ValueError("model configuration must be an object")


@dataclass(frozen=True)
class ModelLease:
    id: str
    owner: str
    model_instance_id: str
    gpu_uuid: str


class GpuProbe(Protocol):
    def snapshot(self) -> list[GpuMemory]: ...


class ModelProcess(Protocol):
    pid: int
    host_pid: int | None
    resident_tensor_bytes: int

    def infer(self, request_id: str, inputs: dict[str, Any], timeout: float) -> Path: ...
    def poll(self) -> int | None: ...
    def stop(self) -> None: ...


@dataclass
class _Instance:
    id: str
    spec: ModelSpec
    gpu_uuid: str
    state: str = "loading"
    process: ModelProcess | None = None
    leases: set[str] = field(default_factory=set)
    inflight: int = 0
    error: str | None = None


Launcher = Callable[[ModelSpec, str, str, str, ProcessSupervisor, Callable[[], bool]], ModelProcess]


class ModelManager:
    def __init__(
        self,
        server_instance_id: str,
        supervisor: ProcessSupervisor,
        runtime_dir: Path,
        *,
        probe: GpuProbe | None = None,
        launcher: Launcher | None = None,
        safety_margin_bytes: int = 512 * 1024 * 1024,
    ):
        if safety_margin_bytes < 0:
            raise ValueError("negative memory safety margin")
        self.server_instance_id = server_instance_id
        self.supervisor = supervisor
        self.runtime_dir = runtime_dir
        self.probe = probe or NvmlGpuProbe()
        self._launcher = launcher
        self._margin = safety_margin_bytes
        self._specs: dict[str, ModelSpec] = {}
        self._instances: dict[str, _Instance] = {}
        self._leases: dict[str, ModelLease] = {}
        self._gpu_locks: dict[str, threading.Lock] = {}
        self._lock = threading.RLock()
        self._loading = threading.Lock()
        self._closed = False

    def register(self, spec: ModelSpec) -> None:
        with self._lock:
            if self._closed or spec.model_id in self._specs:
                raise ValueError("model manager closed or model already registered")
            self._specs[spec.model_id] = spec

    def _devices(self) -> list[GpuMemory]:
        try:
            return self.probe.snapshot()
        except Exception as exc:
            raise ModelRuntimeError("GPU_UNAVAILABLE", f"GPU telemetry unavailable: {exc}") from exc

    @staticmethod
    def _resident_bytes(gpu: GpuMemory, process: ModelProcess) -> int:
        # Avoid reserving loaded weights twice. Keep telemetry itself NVML-only.
        observed = gpu.process_bytes(process.host_pid)
        if observed is not None:
            return observed
        return min(process.resident_tensor_bytes, gpu.total_bytes - gpu.free_bytes)

    def _headroom(self, gpu: GpuMemory) -> int:
        future = sum(
            max(
                0,
                i.spec.peak_memory_bytes
                - (self._resident_bytes(gpu, i.process) if i.process else 0),
            )
            for i in self._instances.values()
            if i.gpu_uuid == gpu.uuid and i.state not in ("failed", "unloaded")
        )
        return gpu.free_bytes - self._margin - future

    def _available(self, gpu: GpuMemory) -> int:
        return max(0, self._headroom(gpu))

    def _lease(self, entry: _Instance, owner: str) -> ModelLease:
        for lease_id in entry.leases:
            if self._leases[lease_id].owner == owner:
                return self._leases[lease_id]
        lease = ModelLease(str(uuid4()), owner, entry.id, entry.gpu_uuid)
        self._leases[lease.id] = lease
        entry.leases.add(lease.id)
        return lease

    def _launch(self, entry: _Instance) -> ModelProcess:
        # Warmup may execute GPU kernels, so it uses the same slot as inference.
        with self._gpu_locks[entry.gpu_uuid]:
            if self._closed:
                raise ModelRuntimeError("SERVER_STOPPING", "server stopped before model load")
            if self._launcher is not None:
                return self._launcher(
                    entry.spec,
                    entry.id,
                    self.server_instance_id,
                    entry.gpu_uuid,
                    self.supervisor,
                    lambda: self._closed,
                )
            from egoflow.infrastructure.model_rpc import launch_model_process

            return launch_model_process(
                entry.spec,
                entry.id,
                self.server_instance_id,
                entry.gpu_uuid,
                self.supervisor,
                lambda: self._closed,
                self.runtime_dir,
            )

    def acquire(self, model_id: str, owner: str) -> ModelLease:
        if not owner:
            raise ValueError("task/run owner is required")
        with self._loading:
            with self._lock:
                if self._closed:
                    raise ModelRuntimeError("SERVER_STOPPING", "model manager is stopping")
                spec = self._specs.get(model_id)
                if spec is None:
                    raise ModelRuntimeError("MODEL_NOT_CONFIGURED", "model is not registered")
                for previous in self._instances.values():
                    if previous.state in ("ready", "busy") and previous.process is not None:
                        if previous.process.poll() is not None:
                            self._stop(previous, error="MODEL_WORKER_EXITED")
                devices = self._devices()
                for entry in self._instances.values():
                    if entry.spec == spec and entry.state in ("ready", "busy"):
                        if entry.process is not None and entry.process.poll() is None:
                            resident = next((g for g in devices if g.uuid == entry.gpu_uuid), None)
                            if resident is not None and self._headroom(resident) >= 0:
                                return self._lease(entry, owner)
                gpu = next(
                    (g for g in devices if self._available(g) >= spec.peak_memory_bytes), None
                )
                if gpu is None:
                    available = max((self._available(g) for g in devices), default=0)
                    raise ModelRuntimeError(
                        "GPU_MEMORY_INSUFFICIENT",
                        f"需要 {spec.peak_memory_bytes} bytes，当前可接纳 {available} bytes",
                    )
                entry = _Instance(str(uuid4()), spec, gpu.uuid)
                self._instances[entry.id] = entry
                self._gpu_locks.setdefault(gpu.uuid, threading.Lock())
            try:
                process = self._launch(entry)
                with self._lock:
                    entry.process = process
                    if self._closed:
                        raise ModelRuntimeError(
                            "SERVER_STOPPING", "server stopped during model load"
                        )
                    current = next((g for g in self._devices() if g.uuid == gpu.uuid), None)
                    observed = self._resident_bytes(current, process) if current else 0
                    if observed > spec.peak_memory_bytes:
                        raise ModelRuntimeError(
                            "MODEL_BUDGET_EXCEEDED", "loaded model exceeds budget"
                        )
                    entry.state = "ready"
                    return self._lease(entry, owner)
            except Exception as exc:
                self._stop(entry, error=getattr(exc, "code", "MODEL_LOAD_FAILED"))
                if isinstance(exc, ModelRuntimeError):
                    raise
                raise ModelRuntimeError("MODEL_LOAD_FAILED", str(exc)) from exc

    def infer(
        self, lease_id: str, request_id: str, inputs: dict[str, Any], *, timeout: float = 3600
    ) -> Path:
        if not 0 < timeout <= 86400:
            raise ValueError("inference timeout outside supported range")
        with self._lock:
            lease = self._leases.get(lease_id)
            if lease is None or self._closed:
                raise ModelRuntimeError("MODEL_LEASE_INVALID", "model lease is no longer valid")
            execution = self._gpu_locks[lease.gpu_uuid]
        with execution:
            with self._lock:
                if lease_id not in self._leases or self._closed:
                    raise ModelRuntimeError("MODEL_LEASE_INVALID", "model lease was released")
                entry = self._instances[lease.model_instance_id]
                process = entry.process
                if process is None or entry.state != "ready" or process.poll() is not None:
                    raise ModelRuntimeError("MODEL_WORKER_EXITED", "model worker is unavailable")
                gpu = next((g for g in self._devices() if g.uuid == entry.gpu_uuid), None)
                if gpu is None or self._headroom(gpu) < 0:
                    raise ModelRuntimeError(
                        "GPU_MEMORY_INSUFFICIENT", "GPU budget is no longer available"
                    )
                entry.state = "busy"
                entry.inflight += 1
            try:
                return process.infer(request_id, inputs, timeout)
            except Exception as exc:
                if isinstance(exc, ModelRuntimeError) and exc.code in {
                    "MODEL_REQUEST_INVALID",
                    "MODEL_REQUEST_CONFLICT",
                    "MODEL_BUSY",
                }:
                    raise
                self._stop(entry, error="MODEL_INFERENCE_FAILED")
                raise ModelRuntimeError("MODEL_INFERENCE_FAILED", str(exc)) from exc
            finally:
                with self._lock:
                    entry.inflight -= 1
                    if entry.state == "busy":
                        entry.state = "ready"

    def release(self, lease_id: str) -> None:
        with self._lock:
            lease = self._leases.pop(lease_id, None)
            if lease is None:
                return
            entry = self._instances[lease.model_instance_id]
            entry.leases.discard(lease_id)
            last = not entry.leases
            if last:
                entry.state = "stopping"
        if last:
            self._stop(entry)

    def _stop(self, entry: _Instance, *, error: str | None = None) -> None:
        with self._lock:
            entry.state = "stopping"
            process = entry.process
        if process is not None:
            process.stop()
        with self._lock:
            for lease_id in entry.leases:
                self._leases.pop(lease_id, None)
            entry.leases.clear()
            entry.error = error
            entry.state = "failed" if error else "unloaded"

    def snapshot(self) -> dict[str, Any]:
        try:
            devices, error = self._devices(), None
        except ModelRuntimeError as exc:
            devices, error = [], str(exc)
        with self._lock:
            for entry in self._instances.values():
                if entry.state in ("ready", "busy") and entry.process is not None:
                    if entry.process.poll() is not None:
                        self._stop(entry, error="MODEL_WORKER_EXITED")
            gpu_map = {g.uuid: g for g in devices}
            return dict(
                server_instance_id=self.server_instance_id,
                sampled_at=datetime.now(UTC).isoformat(),
                telemetry_error=error,
                models=[
                    dict(model_id=s.model_id, revision=s.revision, budget_bytes=s.peak_memory_bytes)
                    for s in self._specs.values()
                ],
                gpus=[
                    dict(
                        uuid=g.uuid,
                        name=g.name,
                        index=g.index,
                        utilization_percent=g.utilization_percent,
                        total_bytes=g.total_bytes,
                        free_bytes=g.free_bytes,
                        available_bytes=self._available(g),
                    )
                    for g in devices
                ],
                instances=[
                    dict(
                        id=i.id,
                        model_id=i.spec.model_id,
                        revision=i.spec.revision,
                        state=i.state,
                        gpu_uuid=i.gpu_uuid,
                        pid=i.process.pid
                        if i.process and i.state not in ("unloaded", "failed")
                        else None,
                        budget_bytes=i.spec.peak_memory_bytes,
                        used_bytes=gpu_map[i.gpu_uuid].process_bytes(i.process.host_pid)
                        if i.process
                        and i.state not in ("unloaded", "failed")
                        and i.gpu_uuid in gpu_map
                        else None,
                        active_leases=len(i.leases),
                        owners=[self._leases[token].owner for token in i.leases],
                        inflight=i.inflight,
                        error=i.error,
                    )
                    for i in self._instances.values()
                ],
            )

    def close(self) -> None:
        with self._lock:
            self._closed = True
            entries = list(self._instances.values())
        # Stop active inference before waiting for a load that may be queued behind it.
        errors = []
        for entry in entries:
            if entry.process is not None and entry.state not in ("unloaded", "failed"):
                try:
                    self._stop(entry)
                except Exception as exc:
                    errors.append(exc)
        with self._loading:
            for entry in list(self._instances.values()):
                if entry.state not in ("unloaded", "failed"):
                    try:
                        self._stop(entry)
                    except Exception as exc:
                        errors.append(exc)
        if errors:
            raise RuntimeError("model worker cleanup failed") from errors[0]
