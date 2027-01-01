"""Only one manager window: a second launch brings the first one forward."""

import ctypes
from ctypes import wintypes

ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9

_handles = []  # a mutex lives as long as its handle, so keep it for the process lifetime


def acquire(name: str) -> bool:
    """False when another process (or an earlier call) already holds the name."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    handle = kernel32.CreateMutexW(None, False, name)
    exists = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    _handles.append(handle)
    return not exists


def show_window(title: str) -> None:
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    window = user32.FindWindowW(None, title)
    if window:
        user32.ShowWindow(window, SW_RESTORE)
        user32.SetForegroundWindow(window)
