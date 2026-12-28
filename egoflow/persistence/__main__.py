"""本地元数据管理入口：python -m egoflow.persistence init|upgrade|status。"""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from alembic.util.exc import CommandError
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from egoflow.core.storage_config import LocalStorageConfig
from egoflow.persistence.sqlite import database_status, initialize_storage


def main() -> None:
    """解析命令行参数，验证存储配置，执行管理操作并输出 JSON 状态。

    init/upgrade 使用同一个可重复执行的初始化升级流程；status 只检查既有状态。
    参数解析错误由 argparse 返回退出码 2；已识别的配置、迁移或存储错误输出到
    stderr 并以退出码 1 结束；成功时向 stdout 输出状态字典。
    """
    # parser 定义允许的命令与参数，Path 类型仅转换路径，不负责创建文件。
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["init", "upgrade", "status"])
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--database-path", type=Path, default=Path(".egoflow/catalog.db"))
    parser.add_argument("--asset-directory", type=Path, default=Path(".egoflow/assets"))
    parser.add_argument("--busy-timeout-ms", type=int, default=5000)
    # options 是解析后的 Namespace；settings 随后执行绝对路径与数值范围校验。
    options = parser.parse_args()
    try:
        settings = LocalStorageConfig(
            project_root=options.project_root,
            database_path=options.database_path,
            asset_directory=options.asset_directory,
            busy_timeout_ms=options.busy_timeout_ms,
        )
        # status 来自实际连接检查，而不是将用户输入原样当作数据库状态输出。
        status = (
            database_status(settings)
            if options.action == "status"
            else initialize_storage(settings)
        )
    except (
        ValidationError,
        SQLAlchemyError,
        CommandError,
        sqlite3.Error,
        OSError,
        RuntimeError,
    ) as error:
        # 错误写到 stderr，保持成功输出可由其他程序直接作为 JSON 读取。
        print(f"metadata: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    # 只有完整操作成功才输出状态，避免失败时产生看似有效的成功响应。
    print(json.dumps(status.as_dict(), indent=2))


if __name__ == "__main__":
    main()
