"""读取边界的可识别错误，不把损坏或不支持的输入伪装为缺失模态。"""

from importlib import import_module
from types import ModuleType


class ReadError(ValueError):
    """code 用于报告/测试分支；message 保留出错路径或操作上下文。"""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(f"{code}: {message}")


def optional_module(name: str, extra: str) -> ModuleType:
    """仅在实际调用读取器时加载原生依赖，基础安装仍能使用数据契约。"""
    try:
        return import_module(name)
    except ImportError as exc:
        raise ReadError("DEPENDENCY_MISSING", f"install egoflow[{extra}] to use {name}") from exc
