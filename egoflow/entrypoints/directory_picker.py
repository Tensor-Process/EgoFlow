"""Select a native directory dialog at startup, with a browser fallback."""

import logging
import os
import platform
import shutil
import subprocess
import threading
from pathlib import Path


class DirectoryPickerError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


class DirectoryPicker:
    def __init__(self, backend: str, command: tuple[str, ...] = ()) -> None:
        self.backend = backend
        self._command = command
        self._guard = threading.Lock()

    def choose(self) -> dict[str, str | bool]:
        if not self._command:
            return {"mode": "web"}
        if not self._guard.acquire(blocking=False):
            raise DirectoryPickerError("PICKER_BUSY", "已有文件夹选择窗口，请先完成或取消选择")
        try:
            if not self._command:
                return {"mode": "web"}
            try:
                result = subprocess.run(
                    self._command,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=300,
                )
            except subprocess.TimeoutExpired:
                raise DirectoryPickerError(
                    "PICKER_TIMEOUT", "文件夹选择已超时，请重新打开选择窗口"
                ) from None
            except OSError:
                return self._fallback()
            if result.returncode == 0:
                # Remove the protocol newline, preserving spaces in directory names.
                directory = result.stdout.removesuffix("\n")
                if directory and os.path.isabs(directory):
                    return {"mode": "native", "cancelled": False, "directory": directory}
                return self._fallback()
            if self.backend == "osascript":
                if "(-128)" in result.stderr:
                    return {"mode": "native", "cancelled": True}
            elif result.returncode == 1:
                # GTK may use exit 1 for both cancellation and a failed display connection.
                display_errors = (
                    "cannot open display",
                    "could not connect to display",
                    "failed to open display",
                    "could not load the qt platform plugin",
                    "no qt platform plugin could be initialized",
                )
                if not any(message in result.stderr.lower() for message in display_errors):
                    return {"mode": "native", "cancelled": True}
            return self._fallback()
        finally:
            self._guard.release()

    def _fallback(self) -> dict[str, str | bool]:
        logging.warning("%s directory dialog unavailable; using web picker", self.backend)
        self._command = ()
        return {"mode": "web"}


def create_directory_picker(initial_directory: Path) -> DirectoryPicker:
    """Detect once during server startup; no user override or GUI Python dependency."""
    system = platform.system()
    if system == "Darwin":
        executable = shutil.which("osascript")
        if executable:
            return DirectoryPicker(
                "osascript",
                (
                    executable,
                    "-e",
                    'POSIX path of (choose folder with prompt "选择数据集文件夹")',
                ),
            )
    elif system == "Linux":
        from egoflow.entrypoints.display_probe import linux_display_available

        desktop = " ".join(
            os.environ.get(key, "") for key in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION")
        ).lower()
        kde = "kde" in desktop or "plasma" in desktop
        tools = ("kdialog", "zenity") if kde else ("zenity", "kdialog")
        available = [(tool, shutil.which(tool)) for tool in tools]
        if any(executable for _, executable in available) and linux_display_available():
            for tool, executable in available:
                if executable:
                    if tool == "zenity":
                        command = (
                            executable,
                            "--file-selection",
                            "--directory",
                            "--title=选择数据集文件夹",
                            f"--filename={initial_directory}{os.sep}",
                        )
                    else:
                        command = (
                            executable,
                            "--title",
                            "选择数据集文件夹",
                            "--getexistingdirectory",
                            str(initial_directory),
                        )
                    return DirectoryPicker(tool, command)
    return DirectoryPicker("web")
