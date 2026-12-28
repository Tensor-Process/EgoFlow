"""Durable local gallery worker. Restart resumes unsealed imports and pending renders."""

import argparse
import os
import time
from contextlib import closing
from pathlib import Path

from egoflow.application.gallery.service import DatasetGallery
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.infrastructure.execution_lock import ExecutionLockBusy


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--backfill-egodex", metavar="VERSION_ID")
    parser.add_argument("--parent-pid", type=int)
    args = parser.parse_args()

    def stopped() -> bool:
        return bool(args.parent_pid and os.getppid() != args.parent_pid)

    with closing(
        DatasetGallery(LocalStorageConfig(project_root=args.project_root), stop_requested=stopped)
    ) as gallery:
        if args.backfill_egodex:
            print(gallery.backfill_egodex(args.backfill_egodex))
            return
        while True:
            if stopped():
                break
            try:
                busy = gallery.work_once()
            except KeyboardInterrupt:
                break
            except ExecutionLockBusy:
                busy = False
            if not args.watch:
                break
            time.sleep(0.2 if busy else 2)


if __name__ == "__main__":
    main()
