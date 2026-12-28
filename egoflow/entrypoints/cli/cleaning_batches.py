"""批量自动清洗命令；工作进程可重启，所有正式指标和决定存入 SQL。"""

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from egoflow.application.cleaning.batches import CleaningService
from egoflow.core.contracts import TimeRange
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.datasets.cleaned import CleanedBatchReader
from egoflow.operators.cleaning import CleaningConfig


def main(argv: list[str] | None = None) -> int:
    # 进程入口：只做参数解析和分派，清洗规则与执行循环都在 CleaningService 中。
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    actions = parser.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create")
    create.add_argument("--source", required=True, type=Path)
    create.add_argument("--config", type=Path)
    work = actions.add_parser("work")
    work.add_argument("--batch-id", required=True)
    work.add_argument("--max-items", type=int)
    show = actions.add_parser("show")
    show.add_argument("--batch-id", required=True)
    accepted = actions.add_parser("accepted", help="read accepted members of a completed batch")
    accepted.add_argument("--batch-id", required=True)
    accepted.add_argument("--after-position", type=int, default=-1)
    accepted.add_argument("--limit", type=int, default=100)
    preview = actions.add_parser(
        "read-video", help="decode one bounded preview batch, without pixels in JSON"
    )
    preview.add_argument("--batch-id", required=True)
    preview.add_argument("--item-id", required=True)
    preview.add_argument("--start-us", type=int)
    preview.add_argument("--end-us", type=int)
    preview.add_argument("--max-samples", type=int, default=2)
    actions.add_parser("list")
    args = parser.parse_args(argv)
    try:
        if args.action in ("accepted", "read-video"):
            with closing(
                CleanedBatchReader(LocalStorageConfig(project_root=args.project_root))
            ) as reader:
                if args.action == "accepted":
                    output: object = reader.list_items(
                        args.batch_id, after_position=args.after_position, limit=args.limit
                    ).model_dump(mode="json")
                else:
                    if (args.start_us is None) != (args.end_us is None):
                        raise ValueError("start-us and end-us must be supplied together")
                    interval = (
                        TimeRange(start_us=args.start_us, end_us=args.end_us)
                        if args.start_us is not None
                        else None
                    )
                    with closing(
                        reader.iter_video(
                            args.batch_id,
                            args.item_id,
                            interval=interval,
                            max_samples=args.max_samples,
                        )
                    ) as batches:
                        batch = next(batches, None)
                        output = {
                            "preview_only": True,
                            "summary": batch.summary().model_dump(mode="json") if batch else None,
                            "frames": [f.model_dump(mode="json") for f in batch.references.frames]
                            if batch
                            else [],
                        }
                print(json.dumps(output, ensure_ascii=False, allow_nan=False, indent=2))
            return 0
        with closing(
            CleaningService(LocalStorageConfig(project_root=args.project_root))
        ) as service:
            result: object
            if args.action == "create":
                # create 固定输入路径清单和配置，返回 batch_id；此时尚未解码视频。
                config = (
                    CleaningConfig.model_validate_json(args.config.read_text())
                    if args.config
                    else None
                )
                result = {"batch_id": service.create(args.source, config)}
            elif args.action == "work":
                # work 按 batch_id 读取已登记的配置，也用于继续上次未完成的文件。
                # max-items 限制本次处理的文件数，不改变批次总数和其余 pending 成员。
                if args.max_items is not None and args.max_items < 1:
                    raise ValueError("max-items must be positive")
                result = service.run(args.batch_id, max_items=args.max_items)
            elif args.action == "show":
                # show/list 只查询 SQL，可在执行器运行期间查看进度。
                result = service.batch(args.batch_id)
            else:
                result = service.batches()
            # stdout 是命令响应；正式指标和决定已经落库，不另外生成 JSON 报告文件。
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), flush=True)
        # 批次正常完成时，即使有 rejected/error 成员也返回 0；成员状态见查询结果。
        return 0
    except (ValueError, OSError, RuntimeError, KeyError, SQLAlchemyError) as exc:
        print(f"cleaning: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
