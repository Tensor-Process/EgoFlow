"""来源目录入口：显式入库、查询固定版本；不隐式初始化数据库。"""

import argparse
import json
import sys
from pathlib import Path
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from egoflow.connectors.contracts import EgoDexOptions, EgoDexSpec, RawVideoSpec
from egoflow.core.contracts import Evidence
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.catalog import SourceCatalog


def main(argv: list[str] | None = None) -> int:
    """将目录服务暴露给本地脚本，成功输出 JSON、失败返回非零状态。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    actions = parser.add_subparsers(dest="action", required=True)
    ingest = actions.add_parser("import")
    ingest.add_argument("--adapter", choices=("raw_video", "egodex"), required=True)
    ingest.add_argument("--source", type=Path, required=True)
    ingest.add_argument("--actor", required=True)
    ingest.add_argument("--declared-split")
    listing = actions.add_parser("list")
    listing.add_argument("--source-id", type=UUID)
    show = actions.add_parser("show")
    show.add_argument("--revision-id", type=UUID, required=True)
    args = parser.parse_args(argv)
    catalog = None
    try:
        catalog = SourceCatalog(LocalStorageConfig(project_root=args.project_root))
        if args.action == "import":
            from egoflow.connectors.sources.local import ADAPTER_VERSION

            if args.adapter == "raw_video" and args.declared_split:
                raise ValueError("declared split is only supported for egodex")
            uri = args.source.resolve(strict=True).as_uri()
            spec = (
                RawVideoSpec(uri=uri, adapter_version=ADAPTER_VERSION)
                if args.adapter == "raw_video"
                else EgoDexSpec(
                    uri=uri,
                    adapter_version=ADAPTER_VERSION,
                    options=EgoDexOptions(
                        declared_split=args.declared_split,
                        split_evidence=(
                            Evidence(
                                kind="user",
                                reference="CLI --declared-split",
                                description=f"User declared split {args.declared_split}",
                            ),
                        )
                        if args.declared_split
                        else (),
                    ),
                )
            )
            print(catalog.import_source(spec, actor=args.actor).model_dump_json(indent=2))
        elif args.action == "show":
            print(catalog.get(args.revision_id).model_dump_json(indent=2))
        else:
            print(json.dumps(catalog.list_revisions(args.source_id), indent=2))
        return 0
    except (ValueError, KeyError, OSError, RuntimeError, SQLAlchemyError) as error:
        print(f"catalog: {error}", file=sys.stderr)
        return 1
    finally:
        if catalog is not None:
            catalog.close()


if __name__ == "__main__":
    raise SystemExit(main())
