"""Opt-in real GPU verification of dataset -> HTTP task -> worker -> playable V2."""

import argparse
import json
import os
import select
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from egoflow.application.gallery.service import DatasetGallery
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.preview_contracts import DatasetCreate
from egoflow.persistence.sqlite import initialize_storage


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--keep-server", action="store_true")
    args = parser.parse_args()
    root = args.project_root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    source = root / "input"
    source.mkdir()
    video = source / "input.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(args.video.resolve()),
            "-t",
            "6",
            "-an",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            str(video),
        ],
        check=True,
    )
    settings = LocalStorageConfig(project_root=root)
    initialize_storage(settings)
    with closing(DatasetGallery(settings)) as gallery:
        version = gallery.repository.create(
            DatasetCreate(name="语义主流程联调", format_type="raw_video")
        )
        gallery.repository.queue_import(version["dataset_id"], source.as_uri())
        gallery.work_once()
        version = gallery.repository.version(version["dataset_id"])
        if version["publication_state"] != "published" or version["completed_count"] != 1:
            raise RuntimeError("validation video import failed")
    project = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env["EGOCAPTIONER_RUNTIME_CONFIG"] = str(args.config.resolve())
    env["PYTHONPATH"] = str(project / "workers/egocaptioner/src") + os.pathsep + str(project)
    stderr = (root / "server.log").open("w")
    server = subprocess.Popen(
        [
            sys.executable,
            "-u",
            str(project / "apps/main.py"),
            "--project-root",
            str(root),
            "--port",
            "0",
        ],
        stdout=subprocess.PIPE,
        stderr=stderr,
        env=env,
    )
    success = False
    try:
        assert server.stdout is not None
        if not select.select([server.stdout], [], [], 30)[0]:
            raise RuntimeError("server startup timed out")
        base = server.stdout.readline().decode().strip().removeprefix("EgoFlow: ")
        assert base.startswith("http://127.0.0.1:"), base
        opener = build_opener(ProxyHandler({}))

        def call(path, body=None):
            request = Request(
                base + path,
                data=json.dumps(body).encode() if body is not None else None,
                headers={"Origin": base, "Content-Type": "application/json"},
            )
            with opener.open(request, timeout=30) as response:
                return json.load(response)

        route = "/api/semantic-caption-tasks"
        capacity = call(route + "/capacity")
        task = call(
            route,
            dict(
                input_version_id=version["id"],
                result_mode="legacy_clips",
                language="zh-CN",
                model_revision=capacity["model_revision"],
                idempotency_key=str(uuid4()),
            ),
        )
        print(json.dumps({"base": base, "task_id": task["id"]}, ensure_ascii=False), flush=True)
        deadline = time.monotonic() + 600
        while task["status"] == "running":
            if time.monotonic() > deadline:
                raise TimeoutError("real GPU task timed out")
            time.sleep(0.5)
            task = call(route + "/" + task["id"])
        assert task["status"] == "completed", task
        clips = call(route + "/" + task["id"] + "/clips")
        assert clips["total"] > 0
        for clip in clips["items"]:
            assert any("\u4e00" <= char <= "\u9fff" for char in clip["description"])
            with opener.open(
                Request(base + clip["video_url"], headers={"Range": "bytes=0-127"})
            ) as response:
                assert response.status == 206 and len(response.read()) == 128
        output = call(f"/api/datasets/{version['dataset_id']}/versions/2/status")
        assert output["publication_state"] == "published"
        report = dict(
            status="passed",
            base=base,
            server_pid=server.pid,
            task=task,
            clips=clips,
            output_version=output,
            model_runtime=call("/api/model-status"),
        )
        (root / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
        success = True
        print(str(root / "report.json"), flush=True)
    finally:
        if not (success and args.keep_server):
            server.terminate()
            server.wait(timeout=30)
        stderr.close()


if __name__ == "__main__":
    main()
