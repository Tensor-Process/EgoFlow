"""Execute one saved cleaning task in an independent process."""

import argparse
from contextlib import closing
from pathlib import Path

from egoflow.application.cleaning.task_runner import CleaningTaskRunner
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.persistence.cleaning_tasks import CleaningTaskRepository


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--database-path", required=True, type=Path)
    parser.add_argument("--asset-directory", required=True, type=Path)
    parser.add_argument("--busy-timeout-ms", required=True, type=int)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--worker-token", required=True)
    args = parser.parse_args()
    settings = LocalStorageConfig(
        project_root=args.project_root,
        database_path=args.database_path,
        asset_directory=args.asset_directory,
        busy_timeout_ms=args.busy_timeout_ms,
    )
    with closing(CleaningTaskRepository(settings)) as repository:
        CleaningTaskRunner(settings, repository).run(args.task_id, args.worker_token)


if __name__ == "__main__":
    main()
