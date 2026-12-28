"""本地视频质检 CLI；结果主存储是 SQL，stdout 仅返回查询响应。"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from egoflow.application.quality import VideoQualityService
from egoflow.core.storage_config import LocalStorageConfig
from egoflow.operators.quality import QualityConfig


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, required=True)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("quality")
    run.add_argument("--revision-id", required=True)
    run.add_argument("--recording-id", required=True)
    run.add_argument("--config", type=Path, help="optional QualityConfig JSON file")
    commands.add_parser("list")
    for name in ("show", "samples", "findings"):
        command = commands.add_parser(name)
        command.add_argument("--scan-id", required=True)
        if name in ("samples", "findings"):
            command.add_argument("--limit", type=int, default=100)
        if name == "samples":
            command.add_argument("--after-frame", type=int, default=-1)
        if name == "findings":
            command.add_argument("--offset", type=int, default=0)
    args = parser.parse_args(argv)
    # CLI 只负责参数、配置和响应格式；业务循环在 VideoQualityService 中。
    # 构造服务不会建库或自动迁移，使用前应显式初始化/升级对应项目。
    service = None
    result: dict[str, Any] | list[dict[str, Any]]
    try:
        service = VideoQualityService(LocalStorageConfig(project_root=args.project_root))
        if args.action == "quality":
            config = (
                QualityConfig.model_validate_json(args.config.read_text())
                if args.config
                else QualityConfig()
            )
            result = service.scan(args.revision_id, args.recording_id, config)
        elif args.action == "list":
            result = service.results.list_scans()
        elif args.action == "show":
            result = service.results.get(args.scan_id)
        elif args.action == "samples":
            result = service.results.samples_page(
                args.scan_id, after_frame=args.after_frame, limit=args.limit
            )
        else:
            result = service.results.findings_page(
                args.scan_id, offset=args.offset, limit=args.limit
            )
        # stdout 是 SQL 查询响应，方便脚本使用；这里没有另写 JSON 报告文件。
        print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))
        # 退出码反映执行状态。检测到黑屏等 check=fail，但执行 succeeded，仍返回 0。
        return 1 if isinstance(result, dict) and result.get("status") == "failed" else 0
    except (ValueError, KeyError, OSError, RuntimeError, SQLAlchemyError) as error:
        print(f"quality: {error}", file=sys.stderr)
        return 1
    finally:
        # 查询命令同样需要释放 SQLAlchemy 引擎；异常返回也会经过此处。
        if service is not None:
            service.close()


if __name__ == "__main__":
    raise SystemExit(main())
