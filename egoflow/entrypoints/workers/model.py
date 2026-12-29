"""Load one registered adapter once and expose bounded, serial gRPC inference."""

import argparse
import importlib
import json
import os
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Protocol, cast

import grpc  # type: ignore[import-untyped]

from egoflow.core.errors import ModelInputError
from egoflow.infrastructure import model_protocol_pb2 as pb
from egoflow.infrastructure.model_rpc import OPTIONS, SERVICE


class ModelAdapter(Protocol):
    def load(self, config: dict[str, Any], output: Path) -> None: ...
    def infer(self, request_id: str, inputs: dict[str, Any]) -> Path: ...


def _host_pid() -> int:
    """Read this worker's PID in the namespace of the host procfs mount."""
    root = Path(os.environ.get("EGOFLOW_HOST_PROC", "/proc"))
    try:
        target = os.readlink(root / "self")
    except OSError:
        return 0
    return int(target) if re.fullmatch(r"[1-9][0-9]{0,9}", target) else 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (
        "adapter",
        "model-id",
        "revision",
        "instance-id",
        "server-id",
        "address",
        "output",
        "config",
    ):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    os.umask(0o077)
    output = Path(args.output).resolve()
    module, name = args.adapter.split(":", 1)
    factory = getattr(importlib.import_module(module), name)
    adapter = cast(ModelAdapter, factory())
    # Includes adapter-defined warmup and CUDA synchronization before Health becomes available.
    adapter.load(json.loads(args.config), output)
    torch = sys.modules.get("torch")
    resident = torch.cuda.memory_allocated() if torch and torch.cuda.is_initialized() else 0
    host_pid = _host_pid()
    mutex = threading.Lock()
    completed: dict[str, tuple[str, str]] = {}

    def health(request: pb.HealthRequest, context: Any) -> pb.HealthReply:
        return pb.HealthReply(
            model_id=args.model_id,
            model_revision=args.revision,
            model_instance_id=args.instance_id,
            server_instance_id=args.server_id,
            pid=os.getpid(),
            resident_tensor_bytes=resident,
            host_pid=host_pid,
        )

    def infer(request: pb.InferRequest, context: Any) -> pb.InferReply:
        if request.model_instance_id != args.instance_id:
            context.abort(grpc.StatusCode.FAILED_PRECONDITION, "stale model instance")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", request.request_id):
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "invalid request ID")
        try:
            inputs = json.loads(request.input_json)
            if not isinstance(inputs, dict):
                raise ValueError("input must be an object")
            fingerprint = json.dumps(inputs, sort_keys=True, allow_nan=False)
        except ValueError as exc:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
        if not mutex.acquire(blocking=False):
            context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "model is busy")
        try:
            if request.request_id in completed:
                previous, previous_path = completed[request.request_id]
                if previous != fingerprint:
                    context.abort(grpc.StatusCode.ALREADY_EXISTS, "request ID has different inputs")
                return pb.InferReply(
                    request_id=request.request_id, result_manifest_path=previous_path
                )
            try:
                path = adapter.infer(request.request_id, inputs).resolve()
                if not path.is_relative_to(output) or not path.is_file():
                    raise ValueError("adapter result escaped output directory")
                if path.stat().st_size > 1024 * 1024 or not isinstance(
                    json.loads(path.read_text()), dict
                ):
                    raise ValueError("adapter result manifest must be a small JSON object")
            except ModelInputError as exc:
                context.set_trailing_metadata((("egoflow-error-code", exc.code),))
                context.abort(grpc.StatusCode.INVALID_ARGUMENT, str(exc))
            except Exception as exc:
                context.abort(grpc.StatusCode.INTERNAL, str(exc))
            completed[request.request_id] = (fingerprint, str(path))
            return pb.InferReply(request_id=request.request_id, result_manifest_path=str(path))
        finally:
            mutex.release()

    with ThreadPoolExecutor(max_workers=2) as executor:
        server = grpc.server(executor, options=OPTIONS, maximum_concurrent_rpcs=2)
        server.add_generic_rpc_handlers(
            (
                grpc.method_handlers_generic_handler(
                    SERVICE,
                    {
                        "Health": grpc.unary_unary_rpc_method_handler(
                            health,
                            request_deserializer=pb.HealthRequest.FromString,
                            response_serializer=pb.HealthReply.SerializeToString,
                        ),
                        "Infer": grpc.unary_unary_rpc_method_handler(
                            infer,
                            request_deserializer=pb.InferRequest.FromString,
                            response_serializer=pb.InferReply.SerializeToString,
                        ),
                    },
                ),
            )
        )
        if not server.add_insecure_port(args.address):
            raise RuntimeError("cannot bind private worker socket")
        server.start()
        server.wait_for_termination()


if __name__ == "__main__":
    main()
