"""
Shared bootstrap: standard-library imports, optional third-party
dependencies (imported defensively so a missing package produces a
clear error instead of a traceback), cross-platform capability flags,
and logging setup.

Every other module in this package does ``from jarvis.deps import *``
instead of re-importing these individually. That is a deliberate,
narrow exception to the usual "avoid star imports" rule: this module
defines an explicit __all__, so the set of names it exports is fully
controlled -- it behaves like a curated namespace (similar in spirit
to ``from tkinter import *``), not an uncontrolled wildcard.
"""
from __future__ import annotations

# §0  Standard-library imports (sorted, no third-party here)
# ──────────────────────────────────────────────────────────────────────────────
import argparse
import ast
import asyncio
import ctypes
import datetime
import fnmatch
import glob
import hashlib
import json
import logging
import math
import os
import pathlib
import platform
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
import uuid
import warnings
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

# ══════════════════════════════════════════════════════════════════════════════
#  USER CONFIGURATION — edit this section, nothing else needs touching
# ══════════════════════════════════════════════════════════════════════════════

# Hugging Face token — eliminates the "unauthenticated requests" warning and
# gives you higher download rate limits for Whisper model files.
# Get yours free at: https://huggingface.co/settings/tokens
# Leave as None to skip (Jarvis still works, just shows a warning).
HF_TOKEN = None
# HF_TOKEN = "hf_xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"

# ══════════════════════════════════════════════════════════════════════════════

# ──────────────────────────────────────────────────────────────────────────────
# §1  Early guards
# ──────────────────────────────────────────────────────────────────────────────
if sys.version_info < (3, 10):
    sys.exit("Jarvis requires Python 3.10 or later.")

# Apply HF token before any HuggingFace library initialises
if HF_TOKEN:
    os.environ["HF_TOKEN"] = HF_TOKEN
    os.environ["HUGGING_FACE_HUB_TOKEN"] = HF_TOKEN  # older HF versions

# Silence pygame's "Hello from the pygame community" banner
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

# ──────────────────────────────────────────────────────────────────────────────
# §2  Third-party imports (each wrapped so missing deps give clear errors)
# ──────────────────────────────────────────────────────────────────────────────
_missing: list[str] = []


def _try_import(pkg: str, import_as: str | None = None) -> Any:
    """Return the module or None; accumulate missing package names."""
    import importlib

    name = import_as or pkg
    try:
        return importlib.import_module(name)
    except ImportError:
        _missing.append(pkg)
        return None
    except Exception:
        # Package is installed but failed to import for environmental reasons
        # (e.g. pyautogui crashing on Linux without a display server).
        # Do NOT add to _missing — it is installed, just conditionally unusable.
        return None


def _try_import_optional(pkg: str) -> Any:
    """
    Like _try_import, but for genuinely optional extras (not listed in
    requirements.txt at all) — never added to _missing / never fatal if
    absent, regardless of the reason (not installed, failed to import,
    anything else).
    """
    import importlib

    try:
        return importlib.import_module(pkg)
    except Exception:
        return None


speech_recognition = _try_import("SpeechRecognition", "speech_recognition")
faster_whisper_mod = _try_import("faster_whisper")
edge_tts_mod = _try_import("edge_tts")
pygame_mod = _try_import("pygame")
sounddevice_mod = _try_import("sounddevice")
soundfile_mod = _try_import("soundfile")
numpy_mod = _try_import("numpy")
requests_mod = _try_import("requests")
psutil_mod = _try_import("psutil")
# pyautogui is optional: it crashes at import on Linux without a display server
# (no DISPLAY / no .Xauthority). We treat it as soft-optional — installed but
# potentially unusable — and never add it to _missing.
pyautogui_mod = _try_import("pyautogui")
pyperclip_mod = _try_import("pyperclip")
rapidfuzz_mod = _try_import("rapidfuzz")
# openwakeword is fully optional: a free, MIT-licensed, local/offline
# wake-word detector (github.com/dscripka/openWakeWord). When present, it
# replaces "transcribe every utterance with Whisper, then check the text
# for the wake word" with a much cheaper continuous audio-level classifier,
# so Whisper only runs once a wake word actually fires. When absent, Jarvis
# falls back to the original text-matching behavior — never required, and
# (unlike pyautogui above) never counted toward the fatal _missing list at
# all, since it isn't in requirements.txt.
openwakeword_mod = _try_import_optional("openwakeword")

# anthropic: the Claude SDK. Optional at runtime so an existing install without
# it still starts; see brain.create_brain().
anthropic = _try_import_optional("anthropic")

if _missing:
    print(
        "ERROR: The following packages are missing. "
        "Activate your .venv and run:\n"
        f"  pip install {' '.join(_missing)}"
    )
    sys.exit(1)

# Now bind convenience aliases
import speech_recognition as sr  # noqa: E402
from faster_whisper import WhisperModel  # noqa: E402
import edge_tts  # noqa: E402
import pygame  # noqa: E402
try:
    import sounddevice as sd  # noqa: E402
    _SOUND_INPUT_ERROR = None
except Exception as _exc:
    # Installed, but there is no usable sound system (no PortAudio library, no
    # sound server). Text mode needs neither, so fail on use, not on import:
    # every caller already handles a microphone that doesn't work.
    _SOUND_INPUT_ERROR = str(_exc)

    class _NoSoundInput:
        def __getattr__(self, name: str) -> Any:
            raise RuntimeError(f"no usable sound input: {_SOUND_INPUT_ERROR}")

    sd = _NoSoundInput()  # type: ignore[assignment]
import soundfile as sf  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402
import psutil  # noqa: E402
import pyperclip  # noqa: E402
from rapidfuzz import fuzz, process as rfuzz_process  # noqa: E402

# pyautogui: bind only if the import succeeded (it fails on Linux without a
# display server). All callers must go through _pyautogui_available() before
# calling any pyautogui function.
_pyautogui_mod = pyautogui_mod  # keep reference from _try_import
if _pyautogui_mod is not None:
    import pyautogui  # noqa: E402  — safe: already imported above by _try_import
    pyautogui.FAILSAFE = False
else:
    # Create a stub so that `import pyautogui` lines elsewhere don't NameError.
    # Any actual call goes through _pyautogui_available() which returns False.
    pyautogui = None  # type: ignore[assignment]

# openwakeword: bind only if installed. All callers must go through
# WakeWordEngine.available before relying on wake-word-model detection.
_HAS_OPENWAKEWORD = openwakeword_mod is not None

# ──────────────────────────────────────────────────────────────────────────────
# §2b  Cross-platform OS layer — detect platform, import optional OS-specific
#      modules, expose capability flags. Nothing here is required; every
#      consumer checks the relevant _HAS_* flag and degrades gracefully.
# ──────────────────────────────────────────────────────────────────────────────
OS_NAME: str = platform.system()          # "Windows" | "Linux" | "Darwin"
IS_WINDOWS: bool = OS_NAME == "Windows"
IS_LINUX: bool = OS_NAME == "Linux"
IS_MACOS: bool = OS_NAME == "Darwin"

_HAS_WIN32 = False
_HAS_WINREG = False
if IS_WINDOWS:
    try:
        import winreg  # noqa: E402  (stdlib, Windows-only)
        _HAS_WINREG = True
    except ImportError:
        pass
    try:
        import win32api  # type: ignore  # noqa: E402
        import win32con  # type: ignore  # noqa: E402
        import win32gui  # type: ignore  # noqa: E402
        import win32process  # type: ignore  # noqa: E402
        _HAS_WIN32 = True
    except ImportError:
        warnings.warn(
            "pywin32 not installed. Some window-management features will "
            "fall back to keyboard shortcuts. Install with: pip install pywin32",
            stacklevel=1,
        )

# Linux: window management via wmctrl/xdotool (CLI tools, not Python libs)
_HAS_WMCTRL = False
_HAS_XDOTOOL = False
if IS_LINUX:
    _HAS_WMCTRL = shutil.which("wmctrl") is not None
    _HAS_XDOTOOL = shutil.which("xdotool") is not None

# macOS: window/system management via AppleScript (osascript, always present)
_HAS_OSASCRIPT = False
if IS_MACOS:
    _HAS_OSASCRIPT = shutil.which("osascript") is not None

# ──────────────────────────────────────────────────────────────────────────────
# §3  Logging setup
# ──────────────────────────────────────────────────────────────────────────────
_LOG_DIR = pathlib.Path.home() / ".jarvis" / "logs"
_LOG_DIR.mkdir(parents=True, exist_ok=True)
_LOG_FILE = _LOG_DIR / f"jarvis_{datetime.date.today().isoformat()}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(name)-20s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(_LOG_FILE, encoding="utf-8"),
    ],
)
log = logging.getLogger("jarvis.core")

if _SOUND_INPUT_ERROR:
    log.warning("No usable sound input (%s); only text mode will work.", _SOUND_INPUT_ERROR)

# Suppress noisy third-party loggers at startup
for _noisy in ("faster_whisper", "urllib3", "httpx", "pygame", "httpcore", "asyncio"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# ──────────────────────────────────────────────────────────────────────────────

# Guarantee these names always exist (even on non-Windows platforms)
# so that ``from .deps import *`` never fails, and callers only need
# to guard *usage* with the relevant _HAS_* flag, exactly as upstream
# code already does.
if not _HAS_WIN32:
    win32api = win32con = win32gui = win32process = None  # type: ignore

__all__ = [
    # stdlib
    'argparse', 'ast', 'asyncio', 'ctypes', 'datetime', 'fnmatch', 'glob',
    'hashlib', 'json', 'logging', 'math', 'os', 'pathlib', 'platform',
    'queue', 're', 'shutil', 'signal', 'socket', 'subprocess', 'sys',
    'tempfile', 'textwrap', 'threading', 'time', 'traceback', 'uuid',
    'warnings',
    'dataclass', 'field', 'Any', 'Callable', 'Optional',
    # third-party (guaranteed importable -- program exits early otherwise)
    'sr', 'WhisperModel', 'edge_tts', 'pygame', 'sd', 'sf', 'np',
    'requests', 'psutil', 'pyperclip', 'fuzz', 'rfuzz_process', 'pyautogui',
    # raw module handles (some call sites check truthiness / call .xxx on these)
    'speech_recognition', 'faster_whisper_mod', 'edge_tts_mod', 'pygame_mod',
    'sounddevice_mod', 'soundfile_mod', 'numpy_mod', 'requests_mod',
    'psutil_mod', 'pyautogui_mod', 'pyperclip_mod', 'rapidfuzz_mod',
    'openwakeword_mod', '_HAS_OPENWAKEWORD', 'anthropic',
    # platform capability flags
    'OS_NAME', 'IS_WINDOWS', 'IS_LINUX', 'IS_MACOS',
    '_HAS_WIN32', '_HAS_WINREG', '_HAS_WMCTRL', '_HAS_XDOTOOL', '_HAS_OSASCRIPT',
    'win32api', 'win32con', 'win32gui', 'win32process',
    # logging
    'log', 'HF_TOKEN',
]
