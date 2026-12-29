"""Puts windows that Quickslop opens in front. Windows keeps those from background programs behind."""
from __future__ import annotations

import ctypes
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path

user32 = ctypes.WinDLL("user32")
_EACH = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [_EACH, wintypes.LPARAM]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
for _name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow"):
    getattr(user32, _name).argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetClassNameW.argtypes = user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetForegroundWindow.restype = wintypes.HWND


def windows() -> list[int]:
    """Every visible window, frontmost first."""
    found: list[int] = []

    def each(window, _) -> bool:
        if user32.IsWindowVisible(window):
            found.append(window)
        return True

    user32.EnumWindows(_EACH(each), 0)
    return found


def _text(read, window: int) -> str:
    text = ctypes.create_unicode_buffer(512)
    read(window, text, 512)
    return text.value


def _owner(window: int) -> int:
    process = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(process))
    return process.value


def folder_windows() -> list[int]:
    return [w for w in windows() if _text(user32.GetClassNameW, w) == "CabinetWClass"]


def bring_forward(window: int) -> None:
    if user32.IsIconic(window):
        user32.ShowWindow(window, 9)  # Restore it.
    # Asking for focus is often refused. Being "always on top" for a moment is not, and leaves it in front.
    for place in (-1, -2):
        user32.SetWindowPos(window, place, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)  # Same size and spot, shown.
    user32.SetForegroundWindow(window)


def show_in_folder(path: str) -> None:
    """Open the file's folder with the file selected."""
    before = set(folder_windows())
    subprocess.Popen(f'explorer /select,"{path}"')
    name = Path(path).parent.name

    def find(waited: float) -> int | None:
        now = folder_windows()
        fresh = next((w for w in now if w not in before), None)
        if fresh or waited < 1.5:
            return fresh
        # Windows may reuse a folder window that was already open.
        return next((w for w in now if _text(user32.GetWindowTextW, w).startswith(name)), None)

    threading.Thread(target=_raise_once_open, args=(find,), daemon=True).start()


def show_program(process: int) -> None:
    """Bring a program's window forward as soon as it has one."""
    find = lambda _: next((w for w in windows() if _owner(w) == process), None)  # noqa: E731
    threading.Thread(target=_raise_once_open, args=(find,), daemon=True).start()


def _raise_once_open(find, patience: float = 8) -> int | None:
    start = time.monotonic()
    while (waited := time.monotonic() - start) < patience:
        if window := find(waited):
            time.sleep(0.15)  # Let it finish opening, or it can slip behind again.
            bring_forward(window)
            return window
        time.sleep(0.05)
    return None
