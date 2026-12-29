"""Typed gRPC calls to a single server-owned model worker over a private UDS."""

import json
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import grpc  # type: ignore[import-untyped]

from egoflow.application.model_manager import ModelRuntimeError, ModelSpec
from egoflow.infrastructure import model_protocol_pb2 as pb
from egoflow.infrastructure.managed_process import ManagedProcess, ProcessSupervisor

SERVICE = "egoflow.model.v1.ModelWorker"
OPTIONS = (
    ("grpc.max_receive_message_length", 1024 * 1024),
    ("grpc.max_send_message_length", 1024 * 1024),
)


class GrpcModelProcess:
    def __init__(
        self,
        child: ManagedProcess,
        channel: Any,
        pid: int,
        output: Path,
        socket_dir: Path,
        instance_id: str,
        resident_tensor_bytes: int = 0,
        host_pid: int | None = None,
    ):
        self.child, self.channel, self.pid = child, channel, pid
        self.host_pid = host_pid
        self.resident_tensor_bytes = resident_tensor_bytes
        self.output, self.socket_dir, self.instance_id = output, socket_dir, instance_id
        self._lock = threading.Lock()
        self._closed = False

    def poll(self) -> int | None:
        return self.child.poll()

    def infer(self, request_id: str, inputs: dict[str, Any], timeout: float) -> Path:
        method = self.channel.unary_unary(
            f"/{SERVICE}/Infer",
            request_serializer=pb.InferRequest.SerializeToString,
            response_deserializer=pb.InferReply.FromString,
        )
        try:
            payload = json.dumps(inputs, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise ModelRuntimeError("MODEL_REQUEST_INVALID", str(exc)) from exc
        try:
            reply = method(
                pb.InferRequest(
                    request_id=request_id, model_instance_id=self.instance_id, input_json=payload
                ),
                timeout=timeout,
            )
        except grpc.RpcError as exc:
            codes = {
                grpc.StatusCode.INVALID_ARGUMENT: "MODEL_REQUEST_INVALID",
                grpc.StatusCode.ALREADY_EXISTS: "MODEL_REQUEST_CONFLICT",
                grpc.StatusCode.RESOURCE_EXHAUSTED: "MODEL_BUSY",
            }
            if exc.code() in codes:
                error = ModelRuntimeError(codes[exc.code()], exc.details())
                for name, value in exc.trailing_metadata() or ():
                    if (
                        name == "egoflow-error-code"
                        and isinstance(value, str)
                        and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", value)
                    ):
                        error.worker_code = value
                raise error from exc
            raise
        if reply.request_id != request_id:
            raise ModelRuntimeError("MODEL_PROTOCOL_INVALID", "inference request identity mismatch")
        path = Path(reply.result_manifest_path).resolve()
        if not path.is_relative_to(self.output) or not path.is_file():
            raise ModelRuntimeError(
                "MODEL_PROTOCOL_INVALID", "result is outside the worker directory"
            )
        if path.stat().st_size > 1024 * 1024 or not isinstance(json.loads(path.read_text()), dict):
            raise ModelRuntimeError("MODEL_PROTOCOL_INVALID", "invalid result manifest")
        return path

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self.child.stop()
            self.channel.close()
            (self.socket_dir / "worker.sock").unlink(missing_ok=True)
            self.socket_dir.rmdir()
            self._closed = True


def launch_model_process(
    spec: ModelSpec,
    instance_id: str,
    server_id: str,
    gpu_uuid: str,
    supervisor: ProcessSupervisor,
    should_stop: Callable[[], bool],
    runtime_dir: Path,
) -> GrpcModelProcess:
    output = (runtime_dir / instance_id).resolve()
    output.mkdir(parents=True, exist_ok=False)
    socket_dir = Path(tempfile.mkdtemp(prefix="egoflow-model-"))
    socket = socket_dir / "worker.sock"
    address = "unix://" + str(socket)
    channel = grpc.insecure_channel(address, options=OPTIONS)
    child: ManagedProcess | None = None
    try:
        with (output / "worker.log").open("ab") as log:
            child = supervisor.spawn(
                [
                    str(spec.python),
                    "-m",
                    "egoflow.entrypoints.workers.model",
                    "--adapter",
                    spec.adapter,
                    "--model-id",
                    spec.model_id,
                    "--revision",
                    spec.revision,
                    "--instance-id",
                    instance_id,
                    "--server-id",
                    server_id,
                    "--address",
                    address,
                    "--output",
                    str(output),
                    "--config",
                    spec.config_json,
                ],
                env={**os.environ, "CUDA_VISIBLE_DEVICES": gpu_uuid},
                log=log,
            )
        health = channel.unary_unary(
            f"/{SERVICE}/Health",
            request_serializer=pb.HealthRequest.SerializeToString,
            response_deserializer=pb.HealthReply.FromString,
        )
        deadline = time.monotonic() + spec.startup_timeout_seconds
        while time.monotonic() < deadline:
            if should_stop():
                raise ModelRuntimeError("SERVER_STOPPING", "server stopped during model load")
            if child.poll() is not None:
                raise ModelRuntimeError(
                    "MODEL_LOAD_FAILED", f"worker exited; see {output / 'worker.log'}"
                )
            try:
                reply = health(pb.HealthRequest(), timeout=0.25)
            except grpc.RpcError:
                time.sleep(0.05)
                continue
            if (
                reply.model_id,
                reply.model_revision,
                reply.model_instance_id,
                reply.server_instance_id,
            ) != (spec.model_id, spec.revision, instance_id, server_id):
                raise ModelRuntimeError("MODEL_PROTOCOL_INVALID", "worker identity mismatch")
            if reply.pid <= 0 or os.getpgid(reply.pid) != child.pid:
                raise ModelRuntimeError(
                    "MODEL_PROTOCOL_INVALID", "worker PID is outside owned group"
                )
            return GrpcModelProcess(
                child,
                channel,
                reply.pid,
                output,
                socket_dir,
                instance_id,
                resident_tensor_bytes=reply.resident_tensor_bytes,
                host_pid=reply.host_pid if reply.host_pid > 0 else None,
            )
        raise ModelRuntimeError(
            "MODEL_LOAD_TIMEOUT", "model did not finish loading before deadline"
        )
    except BaseException:
        if child is not None:
            child.stop()
        channel.close()
        socket.unlink(missing_ok=True)
        socket_dir.rmdir()
        raise
