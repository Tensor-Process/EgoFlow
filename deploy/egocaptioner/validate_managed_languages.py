"""Opt-in real GPU validation of scheduler/model ownership and language isolation.

Use a short video (one 8-second window or less) and an unused output directory.
Creates an isolated catalog; no production batch is annotated.
"""

import argparse
import json
import os
import re
import time
from contextlib import closing
from pathlib import Path

from egoflow.application.cleaning.batches import CleaningService
from egoflow.bootstrap import ApplicationRuntime
from egoflow.connectors.storage.local import verified_open
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.persistence.captions import CaptionRepository
from egoflow.persistence.semantic_caption_tasks import SemanticCaptionTaskRepository
from egoflow.persistence.sqlite import initialize_storage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--video", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    os.environ["EGOCAPTIONER_RUNTIME_CONFIG"] = str(args.config.resolve())
    settings = LocalStorageConfig(project_root=output)
    initialize_storage(settings)
    with closing(CleaningService(settings)) as cleaning:
        batch = cleaning.create(args.video.resolve())
        scanned = cleaning.run(batch)
        assert scanned["counts"]["accepted"] == 1, scanned

    report = {"cases": [], "purpose": "managed language integration, not semantic accuracy"}
    with (
        closing(ApplicationRuntime(settings)) as runtime,
        closing(SemanticCaptionTaskRepository(settings)) as tasks,
        closing(CaptionRepository(settings)) as captions,
    ):
        metadata = runtime.tasks.metadata("semantic_annotation")
        capacity = runtime.tasks.capacity("semantic_annotation")
        report["options"] = metadata
        generations = {}
        for cached in (False, True):
            for language in ("en", "zh-CN"):
                task = runtime.tasks.create_and_start(
                    "semantic_annotation",
                    {
                        "batch_id": batch,
                        "idempotency_key": f"{language}-cached-{cached}",
                        "model_revision": capacity["model_revision"],
                        "task": "full",
                        "language": language,
                        "overlap_us": 0,
                    },
                )
                deadline = time.monotonic() + 300
                while task["status"] == "running":
                    if time.monotonic() > deadline:
                        raise TimeoutError(task)
                    time.sleep(0.2)
                    task = runtime.tasks.get("semantic_annotation", task["id"])
                assert task["status"] == "completed", task
                result = tasks.results(task["id"])
                assert len(result["items"]) == 1, "use a video <= 8 seconds"
                item = result["items"][0]
                assert item["input"]["language"] == language
                assert bool(item["cached"]) == cached
                detail = captions.detail(item["generation_id"])
                with verified_open(captions.asset(detail["artifacts"]["evidence"])) as handle:
                    evidence = json.load(handle)
                has_chinese = bool(re.search(r"[\u4e00-\u9fff]", detail["raw"]))
                assert has_chinese == (language == "zh-CN"), detail["raw"]
                assert ("简体中文" in evidence["prompt"]) == (language == "zh-CN")
                if cached:
                    assert item["generation_id"] == generations[language]
                else:
                    generations[language] = item["generation_id"]
                report["cases"].append(
                    {
                        "language": language,
                        "cached": cached,
                        "task": task,
                        "result": item,
                        "raw": detail["raw"],
                        "prompt": evidence["prompt"],
                    }
                )
                (output / "report.json").write_text(
                    json.dumps(report, ensure_ascii=False, indent=2) + "\n"
                )
                print(f"passed language={language} cached={cached}", flush=True)
        assert generations["en"] != generations["zh-CN"]
        snapshot = runtime.models.snapshot()
        assert len(snapshot["instances"]) == 2, snapshot
        assert all(i["state"] == "unloaded" for i in snapshot["instances"]), snapshot
        report["runtime"] = snapshot
        report["status"] = "passed"
        (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
