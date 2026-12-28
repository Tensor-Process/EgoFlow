"""Task worker and explicit task controls, sharing HTTP admission and lock protocol."""

import argparse
import json
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from egoflow.application.cleaning.tasks import CleaningTasks
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.cleaning_task_contracts import CleaningTaskCreate


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--database-path", type=Path, default=Path(".egoflow/catalog.db"))
    parser.add_argument("--asset-directory", type=Path, default=Path(".egoflow/assets"))
    parser.add_argument("--busy-timeout-ms", type=int, default=5000)
    sub = parser.add_subparsers(dest="action", required=True)
    work = sub.add_parser("work")
    work.add_argument("--task-id", required=True)
    work.add_argument("--worker-token", required=True)
    create = sub.add_parser("create")
    create.add_argument("--request", required=True, type=Path)
    for action in ("pause", "terminate", "resume", "show"):
        child = sub.add_parser(action)
        child.add_argument("--task-id", required=True)
    sub.add_parser("list")
    args = parser.parse_args()
    with closing(
        CleaningTasks(
            LocalStorageConfig(
                project_root=args.project_root,
                database_path=args.database_path,
                asset_directory=args.asset_directory,
                busy_timeout_ms=args.busy_timeout_ms,
            )
        )
    ) as service:
        if args.action == "work":
            service.work(args.task_id, args.worker_token)
            return
        result: Mapping[str, object]
        if args.action == "create":
            result = service.create(
                CleaningTaskCreate.model_validate_json(args.request.read_text())
            )
        elif args.action == "resume":
            result = service.resume(args.task_id)
        elif args.action in ("pause", "terminate"):
            result = service.request_action(args.task_id, args.action)
        elif args.action == "show":
            service.capacity()
            result = service.get(args.task_id)
        else:
            service.capacity()
            result = service.page()
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
