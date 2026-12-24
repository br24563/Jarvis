"""Starting with the computer, running only once, and tidying up old logs."""
from __future__ import annotations

from .deps import Any, IS_MACOS, IS_WINDOWS, log, os, pathlib, sys, time
from .storage import data_file

LOG_DAYS = 14


# ── Start with the computer ──────────────────────────────────────────────────

def _autostart_file() -> pathlib.Path:
    home = pathlib.Path.home()
    if IS_WINDOWS:
        base = pathlib.Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
        return base / "Microsoft/Windows/Start Menu/Programs/Startup/Jarvis.cmd"
    if IS_MACOS:
        return home / "Library/LaunchAgents/com.jarvis.assistant.plist"
    base = pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    return base / "autostart/jarvis.desktop"


def _autostart_text(python: str, folder: str) -> str:
    if IS_WINDOWS:
        # "%" would be expanded in a .cmd file
        python, folder = python.replace("%", "%%"), folder.replace("%", "%%")
        return f'@echo off\r\ncd /d "{folder}"\r\nstart "Jarvis" /min "{python}" -m jarvis\r\n'
    if IS_MACOS:
        import plistlib
        return plistlib.dumps({
            "Label": "com.jarvis.assistant", "ProgramArguments": [python, "-m", "jarvis"],
            "WorkingDirectory": folder, "RunAtLoad": True,
        }).decode()
    quoted = '"' + "".join("\\" + c if c in '"`$\\' else c for c in python) + '"'
    return ("[Desktop Entry]\nType=Application\nName=Jarvis\nComment=Voice assistant\n"
            f"Exec={quoted.replace('%', '%%')} -m jarvis\nPath={folder}\nTerminal=true\n")


def set_autostart(on: bool) -> str:
    path = _autostart_file()
    if not on:
        existed = path.exists()
        path.unlink(missing_ok=True)
        return ("Jarvis no longer starts with your computer." if existed
                else "Jarvis wasn't set to start with your computer.")
    # The folder that holds the package, so `-m jarvis` works uninstalled too
    folder = str(pathlib.Path(__file__).resolve().parent.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(_autostart_text(sys.executable, folder))
    note = (" macOS will ask once whether it may use the microphone." if IS_MACOS else "")
    return f"Jarvis will start when you sign in to your computer.{note}\n({path})"


# ── Only once ────────────────────────────────────────────────────────────────

def claim_single_instance() -> Any | None:
    """
    Returns something to hold on to for as long as Jarvis runs, or None if
    another one is already listening. Two would answer every question twice.
    The system releases the claim however the program ends.
    """
    path = data_file("running.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        if IS_WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


# ── Old logs ─────────────────────────────────────────────────────────────────

def remove_old_logs(folder: pathlib.Path) -> None:
    oldest = time.time() - LOG_DAYS * 86400
    for path in folder.glob("jarvis_*.log"):
        try:
            if path.stat().st_mtime < oldest:
                path.unlink()
        except OSError as exc:
            log.debug("Could not remove %s: %s", path, exc)
