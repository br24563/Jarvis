"""Keeping the user's data safe.

Every file Jarvis owns goes through here. A file is replaced in one step, so a
crash or power cut leaves either the old version or the new one, never half. A
copy is kept next to it (".bak"). If a file is unreadable anyway, it is set
aside rather than overwritten, the copy takes its place, and `take_problems()` says so in words the user can be told.
"""
from __future__ import annotations

from .deps import Any, datetime, json, log, os, pathlib, threading

DATA_DIR = pathlib.Path.home() / ".jarvis"

_lock = threading.RLock()
_problems: list[str] = []


def data_file(name: str) -> pathlib.Path:
    return DATA_DIR / name


def _read(path: pathlib.Path, kind: type) -> Any:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, kind):
        raise ValueError(f"expected {kind.__name__}, found {type(data).__name__}")
    return data


def load_json(path: pathlib.Path, default: Any, what: str) -> Any:
    """
    Read `path`, or return `default` if there is no such file. `what` names the
    contents for the user ("notes"). The type of `default` is the type expected.
    """
    kind = type(default)
    with _lock:
        if not path.exists():
            return default
        try:
            return _read(path, kind)
        except OSError as exc:
            # Can't be read right now, which is not the same as damaged
            log.error("Could not read %s: %s", path, exc)
            raise
        except ValueError as exc:
            log.error("%s is damaged: %s", path, exc)

        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        aside = path.with_name(f"{path.name}.damaged-{stamp}")
        os.replace(path, aside)
        try:
            data = _read(_backup(path), kind)
        except (OSError, ValueError):
            _problems.append(f"The file with your {what} was damaged and I couldn't "
                             f"repair it. I kept it as {aside.name}.")
            return default
        _write(path, data)
        _problems.append(f"The file with your {what} was damaged. I repaired it from "
                         "my copy.")
        return data


def save_json(path: pathlib.Path, data: Any, private: bool = False) -> None:
    """Replace `path` with `data`. Raises OSError if it can't be written."""
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        _write(path, data, private)
        _write(_backup(path), data, private)


def _backup(path: pathlib.Path) -> pathlib.Path:
    return path.with_name(path.name + ".bak")


def _partial(path: pathlib.Path) -> pathlib.Path:
    # Per process: a second Jarvis (--text) may be saving the same file
    return path.with_name(f"{path.name}.{os.getpid()}.tmp")


def _write(path: pathlib.Path, data: Any, private: bool = False) -> None:
    partial = _partial(path)
    mode = 0o600 if private else 0o644
    fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(partial, path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def take_problems() -> list[str]:
    """Problems found since the last call, each a sentence for the user."""
    with _lock:
        found, _problems[:] = list(_problems), []
        return found
