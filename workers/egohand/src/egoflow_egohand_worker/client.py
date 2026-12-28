"""Lightweight gRPC client and CLI; never imports Torch or the model source."""

import argparse
import json
import time
from pathlib import Path
from uuid import uuid4

import grpc
from google.protobuf.json_format import MessageToDict

from .artifacts import sha256
from .protocol import model_worker_pb2 as pb
from .protocol import model_worker_pb2_grpc as rpc


class WorkerClient:
    def __init__(self, socket):
        self.channel = grpc.insecure_channel(f"unix://{Path(socket).resolve()}")
        self.stub = rpc.ModelWorkerStub(self.channel)

    def close(self):
        self.channel.close()

    def wait_ready(self, timeout=300):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                status = self.stub.GetStatus(pb.Empty(), timeout=2)
                if status.state == "READY":
                    return status
                if status.state in {"FAILED", "STOPPING"}:
                    raise RuntimeError(f"Worker is {status.state}: {status.error}")
            except grpc.RpcError as exc:
                if exc.code() != grpc.StatusCode.UNAVAILABLE:
                    raise
            time.sleep(0.2)
        raise TimeoutError("Worker did not become ready; inspect its log")

    def submit(self, video, intrinsics, *, request_id, task_id, run_id, max_frames=0):
        video, intrinsics = Path(video).resolve(), Path(intrinsics).resolve()
        return self.stub.SubmitVideo(
            pb.VideoRequest(
                request_id=request_id,
                task_id=task_id,
                run_id=run_id,
                video_path=str(video),
                video_sha256=sha256(video),
                intrinsics_path=str(intrinsics),
                intrinsics_sha256=sha256(intrinsics),
                max_frames=max_frames,
            ),
            timeout=10,
        )

    def wait(self, request_id, *, timeout=3600, on_progress=None):
        # Transport timeout does not resubmit or cancel the accepted job.
        # Calling this again reconnects to the same persisted request ID.
        stream = self.stub.WatchJob(pb.JobRef(request_id=request_id), timeout=timeout)
        for status in stream:
            if on_progress:
                on_progress(status)
            if status.state in {"FAILED", "CANCELLED"}:
                raise RuntimeError(f"{status.state} {status.error_code}: {status.error_detail}")
            if status.state == "SUCCEEDED":
                return status
        raise RuntimeError("Worker ended the status stream before a terminal result")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True, type=Path)
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--video", type=Path)
    actions.add_argument("--job-id")
    actions.add_argument("--status", action="store_true")
    actions.add_argument("--shutdown", action="store_true")
    parser.add_argument("--intrinsics", type=Path)
    parser.add_argument("--request-id")
    parser.add_argument("--task-id", default="standalone-validation")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--max-frames", type=int, default=0)
    parser.add_argument("--timeout", type=float, default=3600)
    args = parser.parse_args()
    if args.video and not args.intrinsics:
        parser.error("--video requires matching --intrinsics")
    if args.max_frames < 0 or args.timeout <= 0:
        parser.error("Invalid max-frames or timeout")
    client = WorkerClient(args.socket)
    try:
        if args.status:
            result = client.stub.GetStatus(pb.Empty(), timeout=5)
        elif args.shutdown:
            result = client.stub.Shutdown(pb.Empty(), timeout=5)
        else:
            request_id = args.job_id or args.request_id or str(uuid4())
            if args.video:
                client.wait_ready()
                client.submit(
                    args.video,
                    args.intrinsics,
                    request_id=request_id,
                    task_id=args.task_id,
                    run_id=args.run_id or str(uuid4()),
                    max_frames=args.max_frames,
                )
            print(f"request_id={request_id}", flush=True)

            def report(status):
                print(
                    json.dumps(MessageToDict(status, preserving_proto_field_name=True)), flush=True
                )

            result = client.wait(request_id, timeout=args.timeout, on_progress=report)
        print(json.dumps(MessageToDict(result, preserving_proto_field_name=True), indent=2))
    finally:
        client.close()


if __name__ == "__main__":
    main()
