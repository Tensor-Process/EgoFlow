"""Append one repaired snapshot if the specified semantic result is still the branch head."""

import argparse
from pathlib import Path

from egoflow.application.versioning.clip_repair import repair
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.versioning.contracts import Target
from egoflow.persistence.sqlite import metadata_engine
from egoflow.persistence.versioning import history


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--dataset-id", required=True)
    parser.add_argument("--snapshot-id", required=True)
    parser.add_argument("--branch", default="main")
    args = parser.parse_args()
    settings = LocalStorageConfig(project_root=args.project_root.resolve())
    with metadata_engine(settings).connect() as c:
        branch = history.one(
            c,
            """SELECT id,revision FROM dataset_branches
            WHERE dataset_id=:dataset AND name=:branch AND archived=0""",
            dataset=args.dataset_id,
            branch=args.branch,
        )
    target = Target(
        branch_id=branch["id"], revision=branch["revision"], snapshot_id=args.snapshot_id
    )
    print(repair(settings, args.dataset_id, target))


if __name__ == "__main__":
    main()
