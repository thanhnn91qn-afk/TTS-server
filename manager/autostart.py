"""The "start with Windows" switch: one value in the current user's Run key."""

import sys
import winreg

from manager.paths import project_root

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Task Manager's Startup tab records here the entries the user switched off.
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "TTS-Manager"


def command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    python = project_root() / ".venv" / "Scripts" / "pythonw.exe"
    return f'"{python}" "{project_root() / "manager_ui.py"}" --minimized'


def _read(key_path: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            return winreg.QueryValueEx(key, VALUE_NAME)[0]
    except FileNotFoundError:
        return None


def _delete(key_path: str) -> None:
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        pass


def is_enabled() -> bool:
    """True only when Windows will really start this copy of the app."""
    if _read(RUN_KEY) != command():
        return False
    approved = _read(APPROVED_KEY)
    return not (approved and approved[0] & 1)  # an odd first byte means "disabled"


def set_enabled(enabled: bool) -> None:
    _delete(APPROVED_KEY)
    if not enabled:
        _delete(RUN_KEY)
        return
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command())
