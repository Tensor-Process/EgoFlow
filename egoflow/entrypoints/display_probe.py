"""Probe Linux display connections in short-lived processes, without opening windows."""

import ctypes
import ctypes.util
import os
import subprocess
import sys
from typing import Literal

type DisplayProtocol = Literal["wayland", "x11"]


def linux_display_available() -> bool:
    """Use the server's session and credentials; environment variables are only hints."""
    protocols: list[DisplayProtocol] = []
    if any(os.environ.get(key) for key in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XDG_RUNTIME_DIR")):
        protocols.append("wayland")
    if os.environ.get("DISPLAY"):
        protocols.append("x11")
    for protocol in protocols:
        try:
            result = subprocess.run(
                [sys.executable, "-m", __name__, protocol],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return True
    return False


def connect_display(protocol: DisplayProtocol) -> bool:
    """Called only by the probe child; native-library crashes cannot terminate the server."""
    library_name = ctypes.util.find_library("wayland-client" if protocol == "wayland" else "X11")
    if not library_name:
        return False
    try:
        library = ctypes.CDLL(library_name)
        if protocol == "wayland":
            library.wl_display_connect.argtypes = [ctypes.c_char_p]
            library.wl_display_connect.restype = ctypes.c_void_p
            library.wl_display_disconnect.argtypes = [ctypes.c_void_p]
            library.wl_display_disconnect.restype = None
            library.wl_display_roundtrip.argtypes = [ctypes.c_void_p]
            library.wl_display_roundtrip.restype = ctypes.c_int
            display = library.wl_display_connect(None)
            if not display:
                return False
            try:
                return bool(library.wl_display_roundtrip(display) >= 0)
            finally:
                library.wl_display_disconnect(display)
        library.XOpenDisplay.argtypes = [ctypes.c_char_p]
        library.XOpenDisplay.restype = ctypes.c_void_p
        library.XCloseDisplay.argtypes = [ctypes.c_void_p]
        library.XCloseDisplay.restype = ctypes.c_int
        display = library.XOpenDisplay(None)
        if not display:
            return False
        library.XCloseDisplay(display)
        return True
    except (OSError, AttributeError):
        return False


if __name__ == "__main__":
    protocol = sys.argv[1] if len(sys.argv) == 2 else ""
    if sys.platform != "linux" or protocol not in {"x11", "wayland"}:
        sys.exit(1)
    checked: Literal["wayland", "x11"] = "x11" if protocol == "x11" else "wayland"
    sys.exit(0 if connect_display(checked) else 1)
