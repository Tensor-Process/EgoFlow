"""Shallow, paginated browsing of server-side dataset directories."""

from dataclasses import dataclass
from pathlib import Path


class DirectoryBrowserError(ValueError):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class DirectoryEntry:
    name: str
    path: str


@dataclass(frozen=True)
class DirectoryPage:
    root: str
    path: str
    parent: str | None
    entries: tuple[DirectoryEntry, ...]
    next_offset: int | None


class DirectoryBrowser:
    def __init__(self, initial_directory: Path, *, root: Path | None = None) -> None:
        # Match native dialogs: browse readable directories on this filesystem.
        self.root = (root or Path(initial_directory.anchor)).resolve(strict=True)
        self.initial_directory = self.resolve(str(initial_directory))

    def resolve(self, value: str | None = None) -> Path:
        candidate = self.initial_directory if value is None else Path(value).expanduser()
        if not candidate.is_absolute():
            raise DirectoryBrowserError(400, "DIRECTORY_INVALID", "请输入文件夹的绝对路径")
        try:
            target = candidate.resolve()
            if not target.is_relative_to(self.root):
                raise DirectoryBrowserError(403, "DIRECTORY_FORBIDDEN", "文件夹超出可访问范围")
            target = target.resolve(strict=True)
            if not target.is_relative_to(self.root):
                raise DirectoryBrowserError(403, "DIRECTORY_FORBIDDEN", "文件夹超出可访问范围")
            if not target.is_dir():
                raise DirectoryBrowserError(400, "DIRECTORY_INVALID", "所选路径不是文件夹")
            return target
        except DirectoryBrowserError:
            raise
        except FileNotFoundError:
            raise DirectoryBrowserError(
                404, "DIRECTORY_NOT_FOUND", "文件夹不存在或已被移动"
            ) from None
        except PermissionError:
            raise DirectoryBrowserError(
                403, "DIRECTORY_UNREADABLE", "没有读取该文件夹的权限"
            ) from None
        except (OSError, RuntimeError, ValueError):
            raise DirectoryBrowserError(
                400, "DIRECTORY_INVALID", "目录路径无效或无法读取"
            ) from None

    def list(self, value: str | None = None, *, offset: int = 0, limit: int = 100) -> DirectoryPage:
        if offset < 0 or not 1 <= limit <= 200:
            raise DirectoryBrowserError(400, "DIRECTORY_PAGE_INVALID", "目录分页参数无效")
        target = self.resolve(value)
        entries: list[DirectoryEntry] = []
        try:
            for child in target.iterdir():
                if child.name.startswith("."):
                    continue
                try:
                    resolved = self.resolve(str(child))
                except DirectoryBrowserError:
                    continue
                entries.append(DirectoryEntry(child.name, str(resolved)))
        except FileNotFoundError:
            raise DirectoryBrowserError(
                404, "DIRECTORY_NOT_FOUND", "文件夹不存在或已被移动"
            ) from None
        except PermissionError:
            raise DirectoryBrowserError(
                403, "DIRECTORY_UNREADABLE", "没有读取该文件夹的权限"
            ) from None
        except OSError:
            raise DirectoryBrowserError(
                400, "DIRECTORY_INVALID", "目录路径无效或无法读取"
            ) from None
        entries.sort(key=lambda entry: (entry.name.casefold(), entry.name))
        end = offset + limit
        return DirectoryPage(
            root=str(self.root),
            path=str(target),
            parent=None if target == self.root else str(target.parent),
            entries=tuple(entries[offset:end]),
            next_offset=end if end < len(entries) else None,
        )
