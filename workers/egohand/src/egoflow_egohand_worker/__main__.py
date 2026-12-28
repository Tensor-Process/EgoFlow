"""Launch a private Unix-socket worker, owned by the server's PID/start time."""

import argparse
import logging
import os
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import grpc

from .config import WorkerConfig
from .lifecycle import lock_runtime, process_identity, watch_owner
from .logging_utils import configure_logging
from .protocol import model_worker_pb2_grpc as rpc
from .service import WorkerRuntime, WorkerService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--owner-pid", required=True, type=int)
    parser.add_argument("--owner-start", help="Owner /proc start time captured by the caller")
    parser.add_argument(
        "--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default="INFO"
    )
    args = parser.parse_args()
    configure_logging(args.log_level)
    logger = logging.getLogger(__name__)
    logger.info("event=worker_starting owner_pid=%s config=%s", args.owner_pid, args.config)
    os.umask(0o077)
    if os.getpgrp() != os.getpid():
        os.setsid()
    owner = args.owner_start or process_identity(args.owner_pid)
    if args.owner_pid == os.getpid() or owner is None:
        parser.error("A live, distinct owner process is required")
    watch_owner(args.owner_pid, owner)
    config = WorkerConfig.read(args.config)
    config.check_assets()
    _runtime_lock = lock_runtime(config.work_directory)
    socket = args.socket.resolve()
    socket.parent.mkdir(parents=True, exist_ok=True)
    # Never unlink a socket owned by an unrelated live worker.
    if socket.exists():
        parser.error("Socket already exists; choose a new per-instance socket")
    for key in ("XDG_CACHE_HOME", "HF_HOME", "TORCH_HOME"):
        os.environ.setdefault(key, str(config.work_directory / "cache" / key.lower()))
    os.environ.update(HF_HUB_OFFLINE="1", PYOPENGL_PLATFORM="egl")
    from .engine import EgoHandEngine

    runtime = WorkerRuntime(config, EgoHandEngine(config), str(uuid4()))
    stopped = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stopped.set())
    server = grpc.server(ThreadPoolExecutor(max_workers=8))
    rpc.add_ModelWorkerServicer_to_server(WorkerService(runtime), server)
    address = f"unix://{socket}"
    if not server.add_insecure_port(address):
        raise RuntimeError(f"Cannot bind {address}")
    server.start()
    runtime.start()
    logger.info("event=worker_listening instance_id=%s socket=%s", runtime.instance_id, address)
    try:
        while not stopped.wait(0.2):
            if runtime.stop.is_set():
                break
    finally:
        runtime.shutdown()
        server.stop(0.5).wait()
        runtime.executor.join(timeout=2)
        socket.unlink(missing_ok=True)
        # Keep the OS lock until the process really exits; do not race a restart.
        # Even an uninterruptible model-loading thread must not keep CUDA alive.
        logger.info(
            "event=worker_exiting instance_id=%s executor_alive=%s",
            runtime.instance_id,
            runtime.executor.is_alive(),
        )
        os.killpg(os.getpgrp(), signal.SIGKILL)


if __name__ == "__main__":
    main()
