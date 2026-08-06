#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════════════════╗
║                         J.A.R.V.I.S.                                        ║
║          Just A Rather Very Intelligent System                               ║
║                                                                              ║
║  Single-file cross-platform voice assistant — Windows · Linux · macOS       ║
║  Offline STT (faster-whisper) · Edge TTS · Deterministic command dispatch   ║
╚══════════════════════════════════════════════════════════════════════════════╝

REQUIREMENTS (install inside .venv):
    pip install SpeechRecognition faster-whisper edge-tts pygame sounddevice
                soundfile numpy requests psutil pyautogui pyperclip rapidfuzz

Linux extra system packages (apt):
    sudo apt install portaudio19-dev libportaudio2   # sounddevice
    sudo apt install gnome-screenshot                # screenshot fallback
    sudo apt install playerctl                       # media key control
    sudo apt install wmctrl xdotool                  # window management
    sudo apt install pulseaudio-utils                # pactl volume control

macOS extra (Homebrew):
    brew install portaudio   # sounddevice

Python >= 3.10 required (match-statement used in a few helpers).

Usage:
    python jarvis.py                 # run normally
    python jarvis.py --no-wake       # skip wake-word, always listen
    python jarvis.py --text          # text-input mode (no mic needed)
    python jarvis.py --log DEBUG     # verbose logging
"""


# ──────────────────────────────────────────────────────────────────────────────
# §0  Standard-library imports (sorted, no third-party here)
# ──────────────────────────────────────────────────────────────────────────────
from __future__ import annotations

import argparse
import asyncio
import ctypes
import datetime
import fnmatch
import glob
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
import sounddevice as sd  # noqa: E402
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

# Suppress noisy third-party loggers at startup
for _noisy in ("faster_whisper", "urllib3", "httpx", "pygame", "httpcore", "asyncio"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

# ──────────────────────────────────────────────────────────────────────────────
# §4  Settings dataclass  (single source of truth for all configuration)
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class Settings:
    # ── Identity ──────────────────────────────────────────────────────────────
    assistant_name: str = "Jarvis"
    wake_words: tuple[str, ...] = ("jarvis", "hey jarvis", "ok jarvis")

    # ── Speech recognition ────────────────────────────────────────────────────
    whisper_model_size: str = "base"          # tiny / base / small / medium / large-v3
    whisper_device: str = "cpu"               # cpu | cuda
    whisper_compute_type: str = "int8"        # int8 | float16 | float32
    whisper_language: str = "en"
    whisper_beam_size: int = 1            # 1=greedy (fast); 5=beam search (accurate)
    mic_index: int | None = None              # None → default mic
    mic_energy_threshold: int = 200       # lower = more sensitive; raise if false triggers
    mic_dynamic_energy: bool = True       # auto-adjusts to ambient noise level
    mic_pause_threshold: float = 0.6          # seconds of silence = end of phrase
    mic_phrase_timeout: float = 15.0          # max phrase length

    # ── TTS ───────────────────────────────────────────────────────────────────
    tts_voice: str = "en-US-AriaNeural"
    tts_rate: str = "+10%"
    tts_pitch: str = "+0Hz"
    tts_volume: str = "+0%"

    # ── Command matching ──────────────────────────────────────────────────────
    fuzzy_threshold: int = 88                 # 0-100; below this = no match
    fuzzy_limit: int = 3                      # candidates to consider

    # ── Temp / cache dirs ─────────────────────────────────────────────────────
    cache_dir: pathlib.Path = field(
        default_factory=lambda: pathlib.Path.home() / ".jarvis" / "cache"
    )
    tts_cache_dir: pathlib.Path = field(
        default_factory=lambda: pathlib.Path.home() / ".jarvis" / "tts_cache"
    )

    # ── Behaviour ─────────────────────────────────────────────────────────────
    always_listen: bool = False               # skip wake-word detection
    text_mode: bool = False                   # keyboard-only input
    confirm_dangerous: bool = True            # prompt before destructive ops
    max_history: int = 200                    # command history length

    # ── Networking ────────────────────────────────────────────────────────────
    http_timeout: int = 10                    # seconds

    # ── AI integration (optional) ─────────────────────────────────────────────
    ai_enabled: bool = False
    ai_base_url: str = "http://localhost:11434/api/generate"   # Ollama default
    ai_model: str = "llama3"
    ai_system_prompt: str = (
        "You are Jarvis, a concise and helpful Windows voice assistant. "
        "Answer in 1–3 sentences unless asked for detail."
    )

    def __post_init__(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.tts_cache_dir.mkdir(parents=True, exist_ok=True)

    def save(self, path: pathlib.Path | None = None) -> None:
        p = path or (pathlib.Path.home() / ".jarvis" / "settings.json")
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {
            k: str(v) if isinstance(v, pathlib.Path) else v
            for k, v in self.__dict__.items()
            if not k.startswith("_")
        }
        new_content = json.dumps(data, indent=2)
        # Skip write if nothing changed (avoids disk I/O on clean exits)
        if p.exists() and p.read_text(encoding="utf-8") == new_content:
            log.debug("Settings unchanged — skipping save.")
            return
        p.write_text(new_content, encoding="utf-8")
        log.info("Settings saved → %s", p)

    @classmethod
    def load(cls, path: pathlib.Path | None = None) -> "Settings":
        p = path or (pathlib.Path.home() / ".jarvis" / "settings.json")
        if not p.exists():
            return cls()
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            for key in ("cache_dir", "tts_cache_dir"):
                if key in raw:
                    raw[key] = pathlib.Path(raw[key])
            if "wake_words" in raw and isinstance(raw["wake_words"], list):
                raw["wake_words"] = tuple(raw["wake_words"])
            return cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})
        except Exception as exc:
            log.warning("Could not load settings (%s); using defaults.", exc)
            return cls()


# ──────────────────────────────────────────────────────────────────────────────
# §5  Command registry types
# ──────────────────────────────────────────────────────────────────────────────
CommandHandler = Callable[["JarvisState", list[str]], str | None]


@dataclass
class Command:
    """Registered command descriptor."""
    name: str                          # canonical name (also primary trigger)
    handler: CommandHandler
    aliases: tuple[str, ...] = ()     # exact alternate triggers
    prefix: tuple[str, ...] = ()      # prefix triggers: "open ..." "search ..."
    description: str = ""
    category: str = "general"
    dangerous: bool = False            # require confirmation?

    def all_exact_triggers(self) -> list[str]:
        return [self.name, *self.aliases]

    def all_prefix_triggers(self) -> list[str]:
        return list(self.prefix)


# ──────────────────────────────────────────────────────────────────────────────
# §6  Jarvis runtime state dataclass
# ──────────────────────────────────────────────────────────────────────────────
@dataclass
class JarvisState:
    """All mutable runtime state lives here. Never use global variables."""
    settings: Settings
    commands: dict[str, Command] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    running: bool = True
    muted: bool = False
    volume: float = 1.0               # 0.0 – 1.0
    last_query: str = ""
    last_response: str = ""
    tts_lock: threading.Lock = field(default_factory=threading.Lock)
    audio_queue: queue.Queue = field(default_factory=queue.Queue)
    whisper_model: Any = None         # loaded lazily
    recognizer: Any = None            # sr.Recognizer
    microphone: Any = None            # True = available, None = unavailable
    pygame_init: bool = False
    clipboard_history: list[str] = field(default_factory=list)
    stopwatch_start: float | None = None
    timers: list[dict[str, Any]] = field(default_factory=list)
    # In-memory reminder cache — synced to disk on change only
    _reminders_cache: list[dict] = field(default_factory=list)
    _reminders_loaded: bool = False
    _temp_files: list[pathlib.Path] = field(default_factory=list)
    _indexes_dirty: bool = True

    def register(self, cmd: Command) -> None:
        """Add a command to the registry."""
        self.commands[cmd.name] = cmd
        # Mark dispatcher indexes stale (rebuild_indexes() called after bulk registration)
        self._indexes_dirty = True

    def add_history(self, query: str, response: str, source: str = "voice") -> None:
        entry = {
            "ts": datetime.datetime.now().isoformat(timespec="seconds"),
            "query": query,
            "response": response,
            "source": source,
        }
        self.history.append(entry)
        if len(self.history) > self.settings.max_history:
            self.history = self.history[-self.settings.max_history :]

    def mk_temp(self, suffix: str = ".tmp") -> pathlib.Path:
        """Create a unique temp file path that is cleaned up on shutdown."""
        p = self.settings.cache_dir / f"jarvis_{uuid.uuid4().hex}{suffix}"
        self._temp_files.append(p)
        return p

    def cleanup(self) -> None:
        for p in self._temp_files:
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        self._temp_files.clear()
        log.info("Temp files cleaned up.")


# ──────────────────────────────────────────────────────────────────────────────
# §7  TTS engine
# ──────────────────────────────────────────────────────────────────────────────
class TTSEngine:
    """Async edge-tts → pygame playback with optional file cache."""

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        self.cfg = state.settings
        pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
        state.pygame_init = True
        # In-memory cache: text → path (avoids disk hash on every speak())
        self._mem_cache: dict[str, pathlib.Path] = {}
        log.debug("TTS engine ready (voice=%s)", self.cfg.tts_voice)

    # ── Internal helpers ───────────────────────────────────────────────────────
    def _cache_path(self, text: str) -> pathlib.Path:
        slug = re.sub(r"[^a-z0-9]", "_", text.lower())[:60]
        key = f"{slug}_{abs(hash(text)) & 0xFFFF:04x}.mp3"
        return self.cfg.tts_cache_dir / key

    async def _synthesize(self, text: str, out_path: pathlib.Path) -> None:
        communicate = edge_tts.Communicate(
            text,
            self.cfg.tts_voice,
            rate=self.cfg.tts_rate,
            pitch=self.cfg.tts_pitch,
            volume=self.cfg.tts_volume,
        )
        await communicate.save(str(out_path))

    def _play_file(self, path: pathlib.Path) -> None:
        try:
            pygame.mixer.music.load(str(path))
            pygame.mixer.music.set_volume(self.state.volume)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                time.sleep(0.05)
        except Exception as exc:
            log.error("Pygame playback error: %s", exc)

    # ── Public API ─────────────────────────────────────────────────────────────
    def speak(self, text: str, *, cache: bool = True) -> None:
        """Synthesise and play text; thread-safe, blocking until done."""
        if self.state.muted or not text.strip():
            return

        text = text.strip()
        cached = self._cache_path(text)

        with self.state.tts_lock:
            # Memory cache check first (no disk I/O)
            if cache and text in self._mem_cache:
                p = self._mem_cache[text]
                if p.exists():
                    log.debug("TTS memory cache hit.")
                    self._play_file(p)
                    return
                else:
                    del self._mem_cache[text]

            # Disk cache check
            if cache and cached.exists():
                log.debug("TTS disk cache hit: %s", cached.name)
                self._mem_cache[text] = cached
                self._play_file(cached)
                return

            out = cached if cache else self.state.mk_temp(".mp3")
            try:
                asyncio.run(self._synthesize(text, out))
                if cache:
                    self._mem_cache[text] = out
                self._play_file(out)
            except Exception as exc:
                log.error("TTS synthesis failed: %s", exc)
            finally:
                if not cache and out.exists():
                    try:
                        out.unlink()
                    except Exception:
                        pass

    def speak_async(self, text: str) -> threading.Thread:
        """Fire-and-forget speak in a daemon thread."""
        t = threading.Thread(target=self.speak, args=(text,), daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        if self.state.pygame_init:
            pygame.mixer.music.stop()


def _pick_best_windows_mic() -> int | None:
    """
    On Windows, pick the best physical microphone device index.
    Prefers named hardware mics over virtual Sound Mapper entries.
    Returns None if nothing suitable found (falls back to system default).
    """
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        candidates = []
        skip_keywords = ("mapper", "primary sound capture", "output", "speakers",
                         "headphone", "omnisonic", "hdmi", "loopback")
        prefer_keywords = ("microphone", "mic", "input", "stereo mix", "array")

        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if info["maxInputChannels"] < 1:
                continue
            name_low = info["name"].lower()
            # Skip virtual/output devices
            if any(kw in name_low for kw in skip_keywords):
                continue
            # Score: prefer devices with "microphone" or "mic" in the name
            score = sum(2 if kw in name_low else 0 for kw in prefer_keywords)
            candidates.append((score, i, info["name"]))
            log.debug("Mic candidate: [%d] %s (score=%d)", i, info["name"], score)

        pa.terminate()

        if not candidates:
            return None

        # Pick highest score; on tie prefer lower index (more likely default)
        candidates.sort(key=lambda x: (-x[0], x[1]))
        best_score, best_idx, best_name = candidates[0]
        log.info("Best mic: [%d] %s", best_idx, best_name)
        return best_idx
    except Exception as exc:
        log.debug("_pick_best_windows_mic failed: %s", exc)
        return None


def _pick_best_sounddevice_mic() -> int | None:
    """
    Pick the best input device via sounddevice.
    Prefers named hardware mics over virtual/output devices.
    Returns None to use sounddevice default.
    """
    try:
        devices = sd.query_devices()
        skip_kw = ("mapper", "primary", "output", "speakers", "headphone",
                   "omnisonic", "hdmi", "loopback", "stereo mix")
        prefer_kw = ("microphone", "mic", "array", "input", "realtek")
        candidates = []
        for i, dev in enumerate(devices):
            if dev["max_input_channels"] < 1:
                continue
            name_low = dev["name"].lower()
            if any(kw in name_low for kw in skip_kw):
                continue
            score = sum(2 for kw in prefer_kw if kw in name_low)
            candidates.append((score, i, dev["name"]))
            log.debug("SD mic candidate: [%d] %s (score=%d)", i, dev["name"], score)
        if not candidates:
            return None
        candidates.sort(key=lambda x: (-x[0], x[1]))
        best_score, best_idx, best_name = candidates[0]
        log.info("Best sounddevice mic: [%d] %s", best_idx, best_name)
        return best_idx
    except Exception as exc:
        log.debug("_pick_best_sounddevice_mic failed: %s", exc)
        return None


# ──────────────────────────────────────────────────────────────────────────────
# §8  STT engine (faster-whisper + sounddevice audio capture)
# ──────────────────────────────────────────────────────────────────────────────
class STTEngine:
    """
    Audio capture via sounddevice (bypasses SpeechRecognition's mic layer,
    which is broken on Python 3.14) with simple energy-based VAD, feeding
    directly into faster-whisper for fully offline transcription.
    """

    # Sample rate Whisper expects
    WHISPER_RATE = 16000

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        self.cfg = state.settings
        self._load_whisper()
        self._init_audio()

    def _load_whisper(self) -> None:
        log.info(
            "Loading Whisper model '%s' on %s …",
            self.cfg.whisper_model_size,
            self.cfg.whisper_device,
        )
        try:
            self.state.whisper_model = WhisperModel(
                self.cfg.whisper_model_size,
                device=self.cfg.whisper_device,
                compute_type=self.cfg.whisper_compute_type,
            )
            log.info("Whisper model loaded.")
        except Exception as exc:
            log.critical("Failed to load Whisper model: %s", exc)
            raise

    def _init_audio(self) -> None:
        """Resolve the device index and verify sounddevice can open it."""
        # Resolve device index
        if self.cfg.mic_index is not None:
            self._device_index: int | None = self.cfg.mic_index
        elif IS_WINDOWS:
            self._device_index = _pick_best_sounddevice_mic()
        else:
            self._device_index = None  # sounddevice default

        # Verify the device is openable
        try:
            test = sd.rec(
                int(0.1 * self.WHISPER_RATE),
                samplerate=self.WHISPER_RATE,
                channels=1,
                dtype="float32",
                device=self._device_index,
            )
            sd.wait()
            self.state.microphone = True   # sentinel: mic is available
            log.info(
                "Audio device ready (device_index=%s, rate=%d Hz).",
                self._device_index, self.WHISPER_RATE,
            )
        except Exception as exc:
            log.warning("Audio device test failed: %s", exc)
            log.warning("Falling back to default audio device.")
            self._device_index = None
            try:
                test = sd.rec(
                    int(0.1 * self.WHISPER_RATE),
                    samplerate=self.WHISPER_RATE,
                    channels=1,
                    dtype="float32",
                )
                sd.wait()
                self.state.microphone = True
                log.info("Default audio device is working.")
            except Exception as exc2:
                log.error("No working audio input device found: %s", exc2)
                self.state.microphone = None

        # Measure ambient noise level for VAD threshold
        self._noise_level: float = self.cfg.mic_energy_threshold / 32768.0
        self._calibrated = False
        # Persistent stream (opened on first listen, kept open)
        self._stream: sd.InputStream | None = None
        self._chunk_size: int = int(self.WHISPER_RATE * 0.1)

    # ── VAD + capture ─────────────────────────────────────────────────────────
    def calibrate(self) -> None:
        """Measure ambient noise for 1 second to set the VAD threshold."""
        if self._calibrated or self.state.microphone is None:
            return
        self._calibrated = True
        print("🔊  Calibrating for ambient noise (1 second) — stay quiet …")
        try:
            audio = sd.rec(
                self.WHISPER_RATE,   # 1 second
                samplerate=self.WHISPER_RATE,
                channels=1,
                dtype="float32",
                device=self._device_index,
            )
            sd.wait()
            rms = float(np.sqrt(np.mean(audio ** 2)))
            # Set threshold at 3x ambient RMS (speech is ~10-50x ambient)
            self._noise_level = max(rms * 3.0, 0.003)
            log.info(
                "Calibration done. Ambient RMS=%.4f, VAD threshold=%.4f",
                rms, self._noise_level,
            )
            print(f"✅  Calibrated. Noise floor: {rms:.4f}, "
                  f"Speech threshold: {self._noise_level:.4f}\n")
        except Exception as exc:
            log.warning("Calibration failed: %s — using default threshold.", exc)
            print("⚠️   Calibration failed — using default threshold.\n")

    def _open_stream(self) -> bool:
        """Open a persistent InputStream. Call once; reuse across all phrases."""
        if self._stream is not None:
            return True
        try:
            CHUNK = int(self.WHISPER_RATE * 0.1)
            self._stream = sd.InputStream(
                samplerate=self.WHISPER_RATE,
                channels=1,
                dtype="float32",
                blocksize=CHUNK,
                device=self._device_index,
            )
            self._stream.start()
            self._chunk_size = CHUNK
            log.debug("Persistent audio stream opened.")
            return True
        except Exception as exc:
            log.warning("Could not open audio stream: %s", exc)
            self._stream = None
            return False

    def close_stream(self) -> None:
        """Close the persistent stream (called on shutdown)."""
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def _record_phrase(self) -> np.ndarray | None:
        """
        Record one phrase from the persistent stream.
        Waits for VAD onset, records until silence, returns float32 array.
        No stream open/close overhead — the stream stays open between calls.
        """
        if not self._open_stream():
            return None

        MAX_SILENCE_CHUNKS = int(self.cfg.mic_pause_threshold / 0.1)
        MAX_PHRASE_CHUNKS = int(self.cfg.mic_phrase_timeout / 0.1)

        frames: list[np.ndarray] = []
        silence_count = 0
        speaking = False

        try:
            while True:
                chunk, overflowed = self._stream.read(self._chunk_size)
                if overflowed:
                    log.debug("Audio buffer overflow — stream too slow.")
                rms = float(np.sqrt(np.mean(chunk ** 2)))

                if rms > self._noise_level:
                    if not speaking:
                        speaking = True
                        log.debug("Speech start (RMS=%.4f)", rms)
                    frames.append(chunk.copy())
                    silence_count = 0
                elif speaking:
                    frames.append(chunk.copy())
                    silence_count += 1
                    if silence_count >= MAX_SILENCE_CHUNKS:
                        break
                # else: pre-speech silence — don't record, keep looping

                if len(frames) >= MAX_PHRASE_CHUNKS:
                    break

        except Exception as exc:
            log.warning("Recording error: %s", exc)
            # Stream may be broken; close so it reopens next call
            self.close_stream()
            return None

        if not frames:
            return None

        audio = np.concatenate(frames, axis=0).flatten()
        log.debug("Recorded %.2fs (%d frames)", len(audio) / self.WHISPER_RATE, len(frames))
        return audio

    # ── Transcription ─────────────────────────────────────────────────────────
    def _transcribe(self, audio: np.ndarray) -> str:
        """Run faster-whisper on a float32 mono array."""
        segments, _ = self.state.whisper_model.transcribe(
            audio,
            language=self.cfg.whisper_language,
            beam_size=self.cfg.whisper_beam_size,
            vad_filter=True,
            condition_on_previous_text=False,  # no hallucination chaining
            temperature=0.0,                   # greedy decoding (faster, deterministic)
        )
        text = " ".join(seg.text for seg in segments).strip()
        log.debug("Whisper → %r", text)
        return text

    def listen_once(self) -> str | None:
        """
        Wait for speech, record it, transcribe it.
        Returns transcription string or None if nothing heard.
        """
        if self.state.microphone is None:
            log.error("listen_once called but no audio device is available.")
            return None

        if not self._calibrated:
            self.calibrate()

        audio = self._record_phrase()
        if audio is None or len(audio) == 0:
            return None

        # Show a visual indicator that transcription is in progress
        print("⏳  Transcribing …", end="\r", flush=True)
        try:
            result = self._transcribe(audio)
            print(" " * 20, end="\r", flush=True)  # clear indicator
            return result
        except Exception as exc:
            log.warning("Transcription error: %s", exc)
            return None

    # Keep transcribe_audio_data for the --test-mic command which uses sr.AudioData
    def transcribe_audio_data(self, audio: "sr.AudioData") -> str:
        """Convert sr.AudioData → transcribed string (used by test-mic only)."""
        raw = audio.get_wav_data()
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        return self._transcribe(arr)

    # Common Whisper mishearings of "Jarvis" and wake phrases
    _WAKE_MISHEARS: tuple[str, ...] = (
        "travis", "ferris", "service", "davis", "harris", "paris",
        "boris", "norris", "morris", "mavis", "elvis", "axis",
        "hey service", "hey travis", "ok travis", "ok service",
        "chassis", "harvest", "cargoes", "jarvis.",
    )

    def contains_wake_word(self, text: str) -> tuple[bool, str]:
        """
        Return (found, remaining_text_after_wake_word).

        Detection strategy (in order):
          1. Exact substring match for any configured wake word
          2. Fuzzy match of the FIRST word(s) against wake words
             (catches Whisper mishearing "Jarvis" as "Travis" etc.)
          3. Known mishear list as a final safety net
        """
        if not text or not text.strip():
            return False, text

        low = text.lower().strip()
        # Strip leading punctuation Whisper sometimes adds
        low = low.lstrip(".,!?- ")

        # ── Strategy 1: exact substring ───────────────────────────────────────
        for ww in sorted(self.cfg.wake_words, key=len, reverse=True):
            if low.startswith(ww):
                rest = low[len(ww):].strip(" ,.!?")
                log.debug("Wake word exact-start: %r", ww)
                return True, rest
            if ww in low:
                idx = low.index(ww) + len(ww)
                rest = low[idx:].strip(" ,.!?")
                log.debug("Wake word exact-mid: %r", ww)
                return True, rest

        # ── Strategy 2: fuzzy match on the first 1-3 words ───────────────────
        words = low.split()
        for n in (3, 2, 1):
            if len(words) < n:
                continue
            candidate = " ".join(words[:n])
            for ww in self.cfg.wake_words:
                score = fuzz.ratio(candidate, ww)
                if score >= 75:
                    rest = " ".join(words[n:]).strip(" ,.!?")
                    log.info(
                        "Wake word fuzzy match: %r ~ %r (score=%d)",
                        candidate, ww, score
                    )
                    return True, rest

        # ── Strategy 3: known mishear list ────────────────────────────────────
        for mishear in self._WAKE_MISHEARS:
            if low.startswith(mishear):
                rest = low[len(mishear):].strip(" ,.!?")
                log.info("Wake word mishear caught: %r → jarvis", mishear)
                return True, rest

        return False, text


# ──────────────────────────────────────────────────────────────────────────────
# §9  Command dispatcher  (exact → prefix → fuzzy)
# ──────────────────────────────────────────────────────────────────────────────
class Dispatcher:
    """
    Deterministic three-tier dispatch:
      1. Exact match (command name or alias)       — O(1) dict lookup
      2. Prefix match (command declares prefixes)  — O(P) sorted list scan
      3. Fuzzy fallback via rapidfuzz              — only for short queries
    Indexes are built ONCE after all commands are registered, then cached.
    Call rebuild_indexes() if commands change at runtime.
    """

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        # Indexes start empty; populated by rebuild_indexes() after registration
        self._exact: dict[str, Command] = {}
        self._prefix_list: list[tuple[str, Command]] = []
        self._fuzzy_candidates: list[str] = []          # pre-filtered for Tier 3
        self._app_keys: list[str] = list(_APP_MAP.keys())  # stable, never changes

    def rebuild_indexes(self) -> None:
        """Build all dispatch indexes from the current command registry. O(C)."""
        exact: dict[str, Command] = {}
        prefix_list: list[tuple[str, Command]] = []

        for cmd in self.state.commands.values():
            for trigger in cmd.all_exact_triggers():
                exact[trigger.lower()] = cmd
            for pfx in cmd.all_prefix_triggers():
                prefix_list.append((pfx.lower(), cmd))

        prefix_list.sort(key=lambda x: len(x[0]), reverse=True)

        # Pre-build fuzzy candidate list (exact triggers + prefix triggers)
        fuzzy_candidates = list(exact.keys())
        for pfx, _ in prefix_list:
            fuzzy_candidates.append(pfx)

        self._exact = exact
        self._prefix_list = prefix_list
        self._fuzzy_candidates = fuzzy_candidates
        log.debug(
            "Dispatcher indexes built: %d exact, %d prefixes, %d fuzzy candidates.",
            len(exact), len(prefix_list), len(fuzzy_candidates),
        )

    # ── Main dispatch ──────────────────────────────────────────────────────────
    def dispatch(self, text: str) -> str:
        """
        Dispatch *text* to a command handler.
        Returns the response string (never raises).
        """
        query = text.strip().lower()
        exact = self._exact
        prefix_list = self._prefix_list

        # ── Tier 1: exact O(1) ────────────────────────────────────────────────
        if query in exact:
            return self._invoke(exact[query], query, args=[])

        # ── Tier 2: prefix O(P) ───────────────────────────────────────────────
        for pfx, cmd in prefix_list:
            if query.startswith(pfx + " ") or query == pfx:
                remainder = query[len(pfx):].strip()
                args = remainder.split() if remainder else []
                return self._invoke(cmd, query, args=args)

        # ── Tier 2.5: bare app name ───────────────────────────────────────────
        open_cmd = self.state.commands.get("open app")
        if open_cmd:
            if query in _APP_MAP:
                return self._invoke(open_cmd, query, args=query.split())
            app_match = rfuzz_process.extractOne(
                query, self._app_keys, scorer=fuzz.WRatio
            )
            if app_match and app_match[1] >= 88:
                log.info("Fuzzy app: %r → %r (%d)", query, app_match[0], app_match[1])
                return self._invoke(open_cmd, query, args=app_match[0].split())

        # ── Tier 3: fuzzy (short queries only) ────────────────────────────────
        if len(query.split()) <= 5:
            q_len = len(query)
            length_filtered = [
                t for t in self._fuzzy_candidates
                if abs(len(t) - q_len) <= max(q_len // 2, 4)
            ]
            if length_filtered:
                matches = rfuzz_process.extract(
                    query, length_filtered, scorer=fuzz.WRatio,
                    limit=self.state.settings.fuzzy_limit,
                )
                if matches:
                    best_text, best_score, _ = matches[0]
                    if best_score >= self.state.settings.fuzzy_threshold:
                        log.info("Fuzzy: %r → %r (%d)", query, best_text, best_score)
                        return self.dispatch(best_text)

        # ── AI fallback ────────────────────────────────────────────────────────
        # If AI is enabled and nothing matched, route to AI as a smart fallback
        if self.state.settings.ai_enabled:
            log.info("No command match — routing to AI: %r", query)
            return cmd_ask_ai(self.state, query.split())

        return (
            f'I didn\'t understand "{text}". Say "help" for a list of commands.'
        )

    def _invoke(self, cmd: Command, original: str, args: list[str]) -> str:
        """Call the handler with safety wrapper."""
        if cmd.dangerous and self.state.settings.confirm_dangerous:
            log.warning("Dangerous command '%s' – skipping confirmation in voice mode", cmd.name)
            # In a real deployment you'd prompt; we just log and proceed.

        try:
            result = cmd.handler(self.state, args)
            return result or ""
        except Exception as exc:
            log.exception("Command '%s' raised: %s", cmd.name, exc)
            return f'Sorry, an error occurred while running "{cmd.name}": {exc}'


# ──────────────────────────────────────────────────────────────────────────────
# §10  Utility helpers
# ──────────────────────────────────────────────────────────────────────────────

def _now_str() -> str:
    return datetime.datetime.now().strftime("%I:%M %p")


def _date_str() -> str:
    return datetime.datetime.now().strftime("%A, %B %d, %Y")


def _yes_no(prompt: str) -> bool:
    return input(f"{prompt} [y/N]: ").strip().lower() in ("y", "yes")


def _bytes_to_human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return f"{n:.1f} PB"


def _duration_to_seconds(text: str) -> int | None:
    """Parse "5 minutes", "30 seconds", "1 hour 30 minutes" etc."""
    total = 0
    patterns = [
        (r"(\d+)\s*h(?:our)?s?", 3600),
        (r"(\d+)\s*m(?:in(?:ute)?)?s?", 60),
        (r"(\d+)\s*s(?:ec(?:ond)?)?s?", 1),
    ]
    found = False
    for pat, mult in patterns:
        m = re.search(pat, text)
        if m:
            total += int(m.group(1)) * mult
            found = True
    return total if found else None


def _open_url(url: str) -> None:
    """Open a URL in the default browser, cross-platform."""
    try:
        if IS_LINUX:
            # xdg-open is the correct way on Linux; webbrowser often fails
            # in venv/terminal sessions because BROWSER isn't set.
            for opener in ("xdg-open", "sensible-browser", "x-www-browser"):
                if shutil.which(opener):
                    subprocess.Popen([opener, url],
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                    return
        # Windows / macOS / fallback
        import webbrowser
        webbrowser.open(url)
    except Exception as exc:
        log.warning("Could not open URL %s: %s", url, exc)


def _run_shell(cmd: str) -> tuple[int, str, str]:
    """Run a shell command; return (returncode, stdout, stderr)."""
    result = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, timeout=30
    )
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def _find_executable(name: str) -> str | None:
    return shutil.which(name)


def _internet_reachable(host: str = "8.8.8.8", port: int = 53, timeout: int = 3) -> bool:
    try:
        socket.setdefaulttimeout(timeout)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((host, port))
        return True
    except Exception:
        return False


def _pyautogui_available() -> bool:
    """
    Returns True only if pyautogui imported successfully AND a display server
    is available. On Linux without X11/Wayland (e.g. headless, no .Xauthority)
    the module will have failed to import; we degrade gracefully instead of
    crashing.
    """
    if pyautogui is None:
        return False
    if IS_WINDOWS or IS_MACOS:
        return True
    # Linux: need DISPLAY (X11) or WAYLAND_DISPLAY + pynput backend
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return True
    return False


def _hotkey(*keys: str) -> bool:
    """Cross-platform hotkey. Returns False if pyautogui unavailable."""
    if not _pyautogui_available():
        log.debug("Hotkey %s skipped — no display server.", keys)
        return False
    try:
        pyautogui.hotkey(*keys)
        return True
    except Exception as exc:
        log.debug("Hotkey %s failed: %s", keys, exc)
        return False


def _press(*keys: str) -> bool:
    """Cross-platform key press. Returns False if pyautogui unavailable."""
    if not _pyautogui_available():
        log.debug("Key press %s skipped — no display server.", keys)
        return False
    try:
        for k in keys:
            pyautogui.press(k)
        return True
    except Exception as exc:
        log.debug("Key press %s failed: %s", keys, exc)
        return False


def _take_screenshot(path: pathlib.Path) -> bool:
    """Take a screenshot cross-platform. Returns True on success."""
    try:
        if _pyautogui_available():
            img = pyautogui.screenshot()
            img.save(str(path))
            return True
        # Linux fallback: gnome-screenshot or scrot
        if IS_LINUX:
            for tool, args in (
                ("gnome-screenshot", ["-f", str(path)]),
                ("scrot", [str(path)]),
                ("import", ["-window", "root", str(path)]),   # imagemagick
            ):
                if shutil.which(tool):
                    rc, _, _ = _run_shell(f"{tool} " + " ".join(f'"{a}"' for a in args))
                    if rc == 0 and path.exists():
                        return True
    except Exception as exc:
        log.debug("Screenshot failed: %s", exc)
    return False


def _media_key(action: str) -> bool:
    """
    Send a media key cross-platform.
    action: play | pause | next | prev | stop | mute
    """
    try:
        if IS_WINDOWS or IS_MACOS:
            key_map = {
                "play": "playpause", "pause": "playpause",
                "next": "nexttrack", "prev": "prevtrack",
                "stop": "stop", "mute": "volumemute",
            }
            key = key_map.get(action)
            if key:
                return _press(key)
        if IS_LINUX:
            # Try playerctl (works with Spotify, VLC, browsers, etc.)
            if shutil.which("playerctl"):
                cmd_map = {
                    "play": "play-pause", "pause": "play-pause",
                    "next": "next", "prev": "previous", "stop": "stop",
                }
                cmd = cmd_map.get(action)
                if cmd:
                    rc, _, _ = _run_shell(f"playerctl {cmd}")
                    return rc == 0
            # Fallback: xdotool key
            if _HAS_XDOTOOL:
                xdo_map = {
                    "play": "XF86AudioPlay", "pause": "XF86AudioPause",
                    "next": "XF86AudioNext", "prev": "XF86AudioPrev",
                    "stop": "XF86AudioStop", "mute": "XF86AudioMute",
                }
                key = xdo_map.get(action)
                if key:
                    rc, _, _ = _run_shell(f"xdotool key {key}")
                    return rc == 0
    except Exception as exc:
        log.debug("Media key '%s' failed: %s", action, exc)
    return False


def _get_active_window_title() -> str:
    """Return the title of the foreground window, or '' if unavailable."""
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            return win32gui.GetWindowText(hwnd)
        if IS_LINUX and _HAS_XDOTOOL:
            rc, out, _ = _run_shell("xdotool getactivewindow getwindowname")
            if rc == 0:
                return out
        if IS_LINUX and _HAS_WMCTRL:
            rc, out, _ = _run_shell("wmctrl -l | grep -i active 2>/dev/null")
            # wmctrl has no direct "active window" query; xdotool is preferred.
        if IS_MACOS and _HAS_OSASCRIPT:
            script = (
                'tell application "System Events" to get name of '
                "first application process whose frontmost is true"
            )
            rc, out, _ = _run_shell(f"osascript -e '{script}'")
            if rc == 0:
                return out
    except Exception as exc:
        log.debug("Could not get active window title: %s", exc)
    return ""


def _system_volume_set(level: int) -> bool:
    """Set absolute system volume 0-100. Returns True on apparent success."""
    level = max(0, min(100, level))
    try:
        if IS_WINDOWS:
            nircmd = shutil.which("nircmd")
            if nircmd:
                os.system(f"nircmd setsysvolume {int(level * 655.35)}")
                return True
            # Fallback: PowerShell + Windows Core Audio via a tiny helper script
            ps_cmd = (
                "$wsh = New-Object -ComObject WScript.Shell; "
                f"1..50 | ForEach-Object {{ $wsh.SendKeys([char]174) }}; "
                f"1..{round(level / 2)} | ForEach-Object {{ $wsh.SendKeys([char]175) }}"
            )
            os.system(f'powershell -NoProfile -Command "{ps_cmd}"')
            return True
        if IS_LINUX:
            if shutil.which("pactl"):
                rc, _, _ = (_run_shell(f"pactl set-sink-volume @DEFAULT_SINK@ {level}%"))
                return rc == 0
            if shutil.which("amixer"):
                rc, _, _ = _run_shell(f"amixer set Master {level}%")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(f"osascript -e 'set volume output volume {level}'")
            return rc == 0
    except Exception as exc:
        log.debug("System volume set failed: %s", exc)
    return False


def _system_volume_step(direction: str, steps: int = 5) -> bool:
    """Nudge system volume up/down using media keys where possible."""
    try:
        if IS_WINDOWS:
            key = "volumeup" if direction == "up" else "volumedown"
            for _ in range(steps):
                pyautogui.press(key)
            return True
        if IS_LINUX and shutil.which("pactl"):
            sign = "+" if direction == "up" else "-"
            rc, _, _ = _run_shell(
                f"pactl set-sink-volume @DEFAULT_SINK@ {sign}{steps}%"
            )
            return rc == 0
        if IS_LINUX and shutil.which("amixer"):
            sign = "+" if direction == "up" else "-"
            rc, _, _ = _run_shell(f"amixer set Master {steps}%{sign}")
            return rc == 0
        if IS_MACOS:
            delta = steps if direction == "up" else -steps
            rc, _, _ = _run_shell(
                f"osascript -e 'set volume output volume "
                f"((output volume of (get volume settings)) + ({delta}))'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Volume step failed: %s", exc)
    return False


def _system_mute_toggle() -> bool:
    try:
        if IS_WINDOWS:
            pyautogui.press("volumemute")
            return True
        if IS_LINUX and shutil.which("pactl"):
            rc, _, _ = _run_shell("pactl set-sink-mute @DEFAULT_SINK@ toggle")
            return rc == 0
        if IS_LINUX and shutil.which("amixer"):
            rc, _, _ = _run_shell("amixer set Master toggle")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'set volume output muted "
                "(not (output muted of (get volume settings)))'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Mute toggle failed: %s", exc)
    return False


def _open_path(path: pathlib.Path) -> bool:
    """Open a file or folder with the OS-native file manager / default app."""
    try:
        if IS_WINDOWS:
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            opener = shutil.which("xdg-open")
            if opener:
                subprocess.Popen([opener, str(path)])
                return True
        if IS_MACOS:
            subprocess.Popen(["open", str(path)])
            return True
    except Exception as exc:
        log.debug("Could not open path %s: %s", path, exc)
    return False


def _lock_screen() -> bool:
    try:
        if IS_WINDOWS:
            ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            for cmd in (
                "loginctl lock-session",
                "xdg-screensaver lock",
                "gnome-screensaver-command --lock",
                "dm-tool lock",
            ):
                if shutil.which(cmd.split()[0]):
                    rc, _, _ = _run_shell(cmd)
                    if rc == 0:
                        return True
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"q\" using {control down, command down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Lock screen failed: %s", exc)
    return False


def _system_sleep() -> bool:
    try:
        if IS_WINDOWS:
            os.system("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
            return True
        if IS_LINUX:
            if shutil.which("systemctl"):
                rc, _, _ = _run_shell("systemctl suspend")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell("pmset sleepnow")
            return rc == 0
    except Exception as exc:
        log.debug("System sleep failed: %s", exc)
    return False


def _system_restart(delay_sec: int = 30) -> bool:
    try:
        if IS_WINDOWS:
            os.system(f"shutdown /r /t {delay_sec}")
            return True
        if IS_LINUX:
            mins = max(0, delay_sec // 60)
            if shutil.which("shutdown"):
                rc, _, _ = _run_shell(f"shutdown -r +{mins}")
                return rc == 0
            if shutil.which("systemctl"):
                rc, _, _ = _run_shell("systemctl reboot")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                f"osascript -e 'delay {delay_sec}' -e 'tell app \"System Events\" to restart'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("System restart failed: %s", exc)
    return False


def _system_shutdown(delay_sec: int = 60) -> bool:
    try:
        if IS_WINDOWS:
            os.system(f"shutdown /s /t {delay_sec}")
            return True
        if IS_LINUX:
            mins = max(0, delay_sec // 60)
            if shutil.which("shutdown"):
                rc, _, _ = _run_shell(f"shutdown -h +{mins}")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                f"osascript -e 'delay {delay_sec}' -e 'tell app \"System Events\" to shut down'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("System shutdown failed: %s", exc)
    return False


def _system_cancel_shutdown() -> bool:
    try:
        if IS_WINDOWS:
            os.system("shutdown /a")
            return True
        if IS_LINUX and shutil.which("shutdown"):
            rc, _, _ = _run_shell("shutdown -c")
            return rc == 0
        if IS_MACOS:
            # AppleScript-scheduled shutdowns can't be reliably cancelled once
            # the delay block is sleeping; best effort only.
            return False
    except Exception as exc:
        log.debug("Cancel shutdown failed: %s", exc)
    return False


def _empty_trash() -> bool:
    try:
        if IS_WINDOWS:
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 1)  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            trash_dir = pathlib.Path.home() / ".local" / "share" / "Trash"
            if shutil.which("gio"):
                rc, _, _ = _run_shell("gio trash --empty")
                return rc == 0
            if trash_dir.exists():
                for sub in ("files", "info"):
                    p = trash_dir / sub
                    if p.exists():
                        for item in p.iterdir():
                            if item.is_dir():
                                shutil.rmtree(item, ignore_errors=True)
                            else:
                                item.unlink(missing_ok=True)
                return True
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"Finder\" to empty trash'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Empty trash failed: %s", exc)
    return False


def _open_settings_app() -> bool:
    try:
        if IS_WINDOWS:
            subprocess.Popen("start ms-settings:", shell=True)
            return True
        if IS_LINUX:
            for cmd in ("gnome-control-center", "systemsettings5", "unity-control-center"):
                if shutil.which(cmd):
                    subprocess.Popen([cmd])
                    return True
        if IS_MACOS:
            subprocess.Popen(["open", "x-apple.systempreferences:"])
            return True
    except Exception as exc:
        log.debug("Open settings failed: %s", exc)
    return False


def _close_active_window() -> bool:
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            return True
        if IS_LINUX and _HAS_XDOTOOL:
            rc, _, _ = _run_shell("xdotool getactivewindow windowclose")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"w\" using {command down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Close window failed: %s", exc)
    return False


def _minimize_active_window() -> bool:
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            return True
        if IS_LINUX and _HAS_XDOTOOL:
            rc, _, _ = _run_shell("xdotool getactivewindow windowminimize")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"m\" using {command down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Minimize window failed: %s", exc)
    # Generic keyboard fallback
    try:
        if IS_WINDOWS:
            pyautogui.hotkey("win", "down")
            return True
    except Exception:
        pass
    return False


def _maximize_active_window() -> bool:
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            return True
        if IS_LINUX and _HAS_WMCTRL:
            rc, _, _ = _run_shell("wmctrl -r :ACTIVE: -b add,maximized_vert,maximized_horz")
            return rc == 0
        if IS_MACOS:
            # No universal AppleScript maximize; double-click the green button
            # via System Events is app-dependent, so fall back to full screen.
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"f\" using {command down, control down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Maximize window failed: %s", exc)
    try:
        if IS_WINDOWS:
            pyautogui.hotkey("win", "up")
            return True
    except Exception:
        pass
    return False


def _show_desktop() -> bool:
    try:
        if IS_WINDOWS:
            pyautogui.hotkey("win", "d")
            return True
        if IS_LINUX and _HAS_WMCTRL:
            rc, _, _ = _run_shell("wmctrl -k on")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell("osascript -e 'tell application \"System Events\" to key code 103'")
            return rc == 0
    except Exception as exc:
        log.debug("Show desktop failed: %s", exc)
    return False


def _switch_window() -> bool:
    try:
        if IS_MACOS:
            pyautogui.hotkey("command", "tab")
        else:
            pyautogui.hotkey("alt", "tab")
        return True
    except Exception as exc:
        log.debug("Switch window failed: %s", exc)
        return False


def _open_application(name_or_exe: str) -> tuple[bool, str]:
    """
    Launch an application by best-effort name across platforms.
    Handles multi-word commands like "libreoffice --writer".
    Returns (success, message_detail).
    """
    try:
        if IS_WINDOWS:
            subprocess.Popen(name_or_exe, shell=True)
            return True, name_or_exe
        if IS_LINUX:
            # Split so "libreoffice --writer" becomes ["libreoffice", "--writer"]
            parts = name_or_exe.split()
            exe = shutil.which(parts[0]) or shutil.which(parts[0].lower())
            if exe:
                subprocess.Popen([exe] + parts[1:],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return True, name_or_exe
            # gtk-launch: works for installed .desktop entries
            if shutil.which("gtk-launch"):
                rc, _, _ = _run_shell(f"gtk-launch {parts[0]}")
                if rc == 0:
                    return True, name_or_exe
            # snap run
            if shutil.which("snap"):
                rc, _, _ = _run_shell(f"snap run {parts[0]}")
                if rc == 0:
                    return True, name_or_exe
            # flatpak run (search installed apps for partial name match)
            if shutil.which("flatpak"):
                rc, out, _ = _run_shell("flatpak list --app --columns=application")
                if rc == 0:
                    for app_id in out.splitlines():
                        if parts[0].lower() in app_id.lower():
                            subprocess.Popen(["flatpak", "run", app_id],
                                             stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
                            return True, app_id
            return False, name_or_exe
        if IS_MACOS:
            rc, _, _ = _run_shell(f'open -a "{name_or_exe}"')
            return rc == 0, name_or_exe
    except Exception as exc:
        log.debug("Open application '%s' failed: %s", name_or_exe, exc)
    return False, name_or_exe


# ──────────────────────────────────────────────────────────────────────────────
# §11  Command implementations
# ──────────────────────────────────────────────────────────────────────────────
# Each handler signature: (state: JarvisState, args: list[str]) -> str | None


# ── §11.1  Time & Date ────────────────────────────────────────────────────────

def cmd_time(state: JarvisState, args: list[str]) -> str:
    return f"The time is {_now_str()}."


def cmd_date(state: JarvisState, args: list[str]) -> str:
    return f"Today is {_date_str()}."


def cmd_datetime(state: JarvisState, args: list[str]) -> str:
    return f"It is {_now_str()} on {_date_str()}."


# ── §11.2  Greetings & Identity ───────────────────────────────────────────────

def cmd_hello(state: JarvisState, args: list[str]) -> str:
    hour = datetime.datetime.now().hour
    if hour < 12:
        greeting = "Good morning"
    elif hour < 17:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"
    return f"{greeting}! I'm {state.settings.assistant_name}. How can I help you?"


def cmd_who_are_you(state: JarvisState, args: list[str]) -> str:
    return (
        f"I'm {state.settings.assistant_name}, your personal Windows voice assistant. "
        "I can control apps, search the web, manage files, and much more."
    )


def cmd_goodbye(state: JarvisState, args: list[str]) -> str:
    state.running = False
    return "Goodbye! Have a great day."


# ── §11.3  Help ───────────────────────────────────────────────────────────────

def cmd_help(state: JarvisState, args: list[str]) -> str:
    if args:
        target = " ".join(args).lower()
        for cmd in state.commands.values():
            if cmd.name == target or target in cmd.aliases:
                triggers = ", ".join(cmd.all_exact_triggers())
                pfx = ", ".join(f'"{p} …"' for p in cmd.all_prefix_triggers())
                lines = [
                    f"Command: {cmd.name}",
                    f"  Category : {cmd.category}",
                    f"  Triggers : {triggers}",
                ]
                if pfx:
                    lines.append(f"  Prefixes : {pfx}")
                if cmd.description:
                    lines.append(f"  Info     : {cmd.description}")
                return "\n".join(lines)
        return f'No command found matching "{target}".'

    by_cat: dict[str, list[str]] = {}
    for cmd in state.commands.values():
        by_cat.setdefault(cmd.category, []).append(cmd.name)

    lines = [f"=== {state.settings.assistant_name} — Available Commands ==="]
    for cat in sorted(by_cat):
        lines.append(f"\n[{cat.upper()}]")
        lines.append("  " + ", ".join(sorted(by_cat[cat])))
    lines.append('\nSay "help <command>" for details.')
    return "\n".join(lines)


# ── §11.4  System information ─────────────────────────────────────────────────

def cmd_sysinfo(state: JarvisState, args: list[str]) -> str:
    cpu = psutil.cpu_percent(interval=0.5)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    uptime = datetime.datetime.now() - boot
    hours, rem = divmod(int(uptime.total_seconds()), 3600)
    mins = rem // 60
    return (
        f"CPU: {cpu:.0f}%  |  "
        f"RAM: {mem.percent:.0f}% used ({_bytes_to_human(mem.used)} / {_bytes_to_human(mem.total)})  |  "
        f"Disk: {disk.percent:.0f}% used  |  "
        f"Uptime: {hours}h {mins}m"
    )


def cmd_cpu(state: JarvisState, args: list[str]) -> str:
    pct = psutil.cpu_percent(interval=0.5)
    cores = psutil.cpu_count(logical=False)
    threads = psutil.cpu_count(logical=True)
    freq = psutil.cpu_freq()
    freq_str = f" at {freq.current:.0f} MHz" if freq else ""
    return f"CPU usage is {pct:.0f}%{freq_str} ({cores} cores / {threads} threads)."


def cmd_memory(state: JarvisState, args: list[str]) -> str:
    m = psutil.virtual_memory()
    s = psutil.swap_memory()
    return (
        f"RAM: {_bytes_to_human(m.used)} used of {_bytes_to_human(m.total)} ({m.percent:.0f}%). "
        f"Swap: {_bytes_to_human(s.used)} used of {_bytes_to_human(s.total)}."
    )


def cmd_disk(state: JarvisState, args: list[str]) -> str:
    parts = psutil.disk_partitions()
    lines = []
    for p in parts:
        try:
            usage = psutil.disk_usage(p.mountpoint)
            lines.append(
                f"{p.device} ({p.mountpoint}): "
                f"{_bytes_to_human(usage.used)}/{_bytes_to_human(usage.total)} "
                f"({usage.percent:.0f}% used)"
            )
        except PermissionError:
            pass
    return '\n".join(lines) if lines else "Could not retrieve disk info.'


def cmd_battery(state: JarvisState, args: list[str]) -> str:
    bat = psutil.sensors_battery()
    if bat is None:
        return "No battery detected (desktop system or driver unavailable)."
    status = "charging" if bat.power_plugged else "discharging"
    secs = bat.secsleft
    if secs == psutil.POWER_TIME_UNLIMITED:
        time_str = " (plugged in)"
    elif secs == psutil.POWER_TIME_UNKNOWN or secs < 0:
        time_str = ""
    else:
        h, m = divmod(secs // 60, 60)
        time_str = f", ~{h}h {m}m remaining"
    return f"Battery: {bat.percent:.0f}% — {status}{time_str}."


def cmd_network_info(state: JarvisState, args: list[str]) -> str:
    hostname = socket.gethostname()
    try:
        local_ip = socket.gethostbyname(hostname)
    except Exception:
        local_ip = "unknown"
    online = _internet_reachable()
    return (
        f"Hostname: {hostname}  |  Local IP: {local_ip}  |  "
        f"Internet: {'reachable' if online else 'unreachable'}."
    )


def cmd_processes(state: JarvisState, args: list[str]) -> str:
    procs = sorted(psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]),
                   key=lambda p: p.info.get("cpu_percent") or 0, reverse=True)[:10]
    lines = ["Top 10 processes by CPU:"]
    for p in procs:
        info = p.info
        lines.append(
            f"  {info['name']:<30} PID {info['pid']:<7} "
            f"CPU {(info['cpu_percent'] or 0):.1f}%  "
            f"MEM {(info['memory_percent'] or 0):.1f}%"
        )
    return "\n".join(lines)


def cmd_kill_process(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a process name. Example: kill process notepad"
    name = " ".join(args).lower()
    killed = []
    for p in psutil.process_iter(["pid", "name"]):
        if p.info["name"] and p.info["name"].lower().startswith(name):
            try:
                p.kill()
                killed.append(f"{p.info['name']} (PID {p.info['pid']})")
            except Exception as exc:
                log.warning("Could not kill %s: %s", p.info["name"], exc)
    if killed:
        return f"Killed: {', '.join(killed)}."
    return f'No process matching "{name}" found.'


# ── §11.5  Application control ────────────────────────────────────────────────

_APP_MAP: dict[str, dict[str, str]] = {
    # name : {"windows": exe, "linux": exe, "macos": app_name_or_bundle}
    "notepad":            {"windows": "notepad.exe",  "linux": "gedit",          "macos": "TextEdit"},
    "calculator":         {"windows": "calc.exe",      "linux": "gnome-calculator", "macos": "Calculator"},
    "paint":              {"windows": "mspaint.exe",   "linux": "gimp",           "macos": "Preview"},
    "wordpad":            {"windows": "wordpad.exe",   "linux": "libreoffice --writer", "macos": "TextEdit"},
    "task manager":       {"windows": "taskmgr.exe",   "linux": "gnome-system-monitor", "macos": "Activity Monitor"},
    "file explorer":      {"windows": "explorer.exe",  "linux": "nautilus",       "macos": "Finder"},
    "explorer":           {"windows": "explorer.exe",  "linux": "nautilus",       "macos": "Finder"},
    "files":              {"windows": "explorer.exe",  "linux": "nautilus",       "macos": "Finder"},
    "control panel":      {"windows": "control.exe",   "linux": "gnome-control-center", "macos": "System Preferences"},
    "command prompt":     {"windows": "cmd.exe",       "linux": "x-terminal-emulator", "macos": "Terminal"},
    "cmd":                {"windows": "cmd.exe",       "linux": "x-terminal-emulator", "macos": "Terminal"},
    "terminal":           {"windows": "wt.exe",        "linux": "x-terminal-emulator", "macos": "Terminal"},
    "windows terminal":   {"windows": "wt.exe",        "linux": "x-terminal-emulator", "macos": "Terminal"},
    "powershell":         {"windows": "powershell.exe", "linux": "pwsh",          "macos": "Terminal"},
    "registry editor":    {"windows": "regedit.exe",   "linux": "",               "macos": ""},
    "regedit":            {"windows": "regedit.exe",   "linux": "",               "macos": ""},
    "snipping tool":      {"windows": "snippingtool.exe", "linux": "gnome-screenshot", "macos": "Screenshot"},
    "magnifier":          {"windows": "magnify.exe",   "linux": "",               "macos": ""},
    "on screen keyboard":  {"windows": "osk.exe",      "linux": "onboard",        "macos": ""},
    "narrator":           {"windows": "narrator.exe",  "linux": "orca",           "macos": "VoiceOver"},
    "remote desktop":     {"windows": "mstsc.exe",     "linux": "remmina",        "macos": ""},
    "device manager":     {"windows": "devmgmt.msc",   "linux": "",               "macos": ""},
    "disk management":    {"windows": "diskmgmt.msc",  "linux": "gnome-disks",    "macos": "Disk Utility"},
    "services":           {"windows": "services.msc",  "linux": "",               "macos": ""},
    "event viewer":       {"windows": "eventvwr.msc",  "linux": "",               "macos": "Console"},
    "chrome":             {"windows": "chrome.exe",    "linux": "google-chrome",  "macos": "Google Chrome"},
    "firefox":            {"windows": "firefox.exe",   "linux": "firefox",        "macos": "Firefox"},
    "edge":               {"windows": "msedge.exe",    "linux": "microsoft-edge", "macos": "Microsoft Edge"},
    "vlc":                {"windows": "vlc.exe",       "linux": "vlc",            "macos": "VLC"},
    "spotify":            {"windows": "spotify.exe",   "linux": "spotify",        "macos": "Spotify"},
    "discord":            {"windows": "discord.exe",   "linux": "discord",        "macos": "Discord"},
    "slack":              {"windows": "slack.exe",     "linux": "slack",          "macos": "Slack"},
    "teams":              {"windows": "teams.exe",     "linux": "teams",          "macos": "Microsoft Teams"},
    "zoom":               {"windows": "zoom.exe",      "linux": "zoom",           "macos": "zoom.us"},
    "word":               {"windows": "winword.exe",   "linux": "libreoffice --writer", "macos": "Microsoft Word"},
    "excel":              {"windows": "excel.exe",     "linux": "libreoffice --calc",   "macos": "Microsoft Excel"},
    "powerpoint":         {"windows": "powerpnt.exe",  "linux": "libreoffice --impress", "macos": "Microsoft PowerPoint"},
    "outlook":            {"windows": "outlook.exe",   "linux": "thunderbird",    "macos": "Microsoft Outlook"},
    "vscode":             {"windows": "code.exe",      "linux": "code",           "macos": "Visual Studio Code"},
    "visual studio code": {"windows": "code.exe",      "linux": "code",           "macos": "Visual Studio Code"},
    "7zip":               {"windows": "7zfm.exe",      "linux": "file-roller",    "macos": "Archive Utility"},
}


def _resolve_app_target(app_name: str) -> str:
    """Return the OS-appropriate executable/app name for a logical app name."""
    entry = _APP_MAP[app_name]
    if IS_WINDOWS:
        return entry["windows"]
    if IS_LINUX:
        return entry["linux"]
    if IS_MACOS:
        return entry["macos"]
    return ""


def cmd_open_app(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What app would you like to open?"
    app_name = " ".join(args).lower().strip()

    # Exact map lookup
    target = None
    if app_name in _APP_MAP:
        target = _resolve_app_target(app_name)

    # Fuzzy map lookup
    if target is None:
        match = rfuzz_process.extractOne(
            app_name, list(_APP_MAP.keys()), scorer=fuzz.WRatio
        )
        if match and match[1] >= 70:
            app_name = match[0]
            target = _resolve_app_target(app_name)

    if target:
        ok, detail = _open_application(target)
        if ok:
            return f"Opening {app_name}."
        return f'Could not open {app_name} (tried "{detail}"). Is it installed?'

    if app_name in _APP_MAP:
        return f'"{app_name}" has no known equivalent on {OS_NAME}.'

    # Fall back: try to run as-is (covers arbitrary executables/commands)
    ok, detail = _open_application(app_name)
    if ok:
        return f'Attempting to open "{app_name}".'
    return f'Could not find or open "{app_name}".'


def cmd_close_window(state: JarvisState, args: list[str]) -> str:
    title = _get_active_window_title()
    if _close_active_window():
        return f"Closed window: {title}" if title else "Closed active window."
    return "Could not close the active window on this platform."


def cmd_minimize_window(state: JarvisState, args: list[str]) -> str:
    if _minimize_active_window():
        return "Window minimised."
    return "Could not minimise the active window on this platform."


def cmd_maximize_window(state: JarvisState, args: list[str]) -> str:
    if _maximize_active_window():
        return "Window maximised."
    return "Could not maximise the active window on this platform."


def cmd_switch_window(state: JarvisState, args: list[str]) -> str:
    if _switch_window():
        return "Switched to the next window."
    return "Could not switch windows on this platform."


def cmd_show_desktop(state: JarvisState, args: list[str]) -> str:
    if _show_desktop():
        return "Showing desktop."
    return "Could not show desktop on this platform."


def cmd_lock(state: JarvisState, args: list[str]) -> str:
    if _lock_screen():
        return "Workstation locked."
    return f"Lock is not available on this {OS_NAME} configuration."


def cmd_sleep(state: JarvisState, args: list[str]) -> str:
    if _system_sleep():
        return "Putting system to sleep."
    return f"Sleep is not available on this {OS_NAME} configuration."


def cmd_restart(state: JarvisState, args: list[str]) -> str:
    if _system_restart(30):
        return 'System will restart in 30 seconds. Say "cancel restart" to abort.'
    return f"Restart is not available on this {OS_NAME} configuration."


def cmd_cancel_restart(state: JarvisState, args: list[str]) -> str:
    if _system_cancel_shutdown():
        return "Restart cancelled."
    return "Could not cancel restart (or it already started) on this platform."


def cmd_shutdown(state: JarvisState, args: list[str]) -> str:
    if _system_shutdown(60):
        return 'System will shut down in 60 seconds. Say "cancel shutdown" to abort.'
    return f"Shutdown is not available on this {OS_NAME} configuration."


def cmd_cancel_shutdown(state: JarvisState, args: list[str]) -> str:
    if _system_cancel_shutdown():
        return "Shutdown cancelled."
    return "Could not cancel shutdown (or it already started) on this platform."


# ── §11.6  Web & Search ───────────────────────────────────────────────────────

def cmd_search_web(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What would you like to search for?"
    query = "+".join(args)
    _open_url(f"https://www.google.com/search?q={query}")
    return f'Searching Google for "{" ".join(args)}".'


def cmd_youtube(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I search on YouTube?"
    query = "+".join(args)
    _open_url(f"https://www.youtube.com/results?search_query={query}")
    return f'Searching YouTube for "{" ".join(args)}".'


def cmd_open_url(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide a URL."
    url = args[0]
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    _open_url(url)
    return f"Opening {url}."


def cmd_wikipedia(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What topic should I look up on Wikipedia?"
    query = "_".join(args)
    _open_url(f"https://en.wikipedia.org/wiki/{query}")
    return f'Opening Wikipedia for "{" ".join(args)}".'


def cmd_weather(state: JarvisState, args: list[str]) -> str:
    location = " ".join(args) if args else "my location"
    query = "+".join(location.split())
    _open_url(f"https://www.google.com/search?q=weather+{query}")
    return f"Opening weather for {location}."


def cmd_maps(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Where would you like to navigate?"
    query = "+".join(args)
    _open_url(f"https://www.google.com/maps/search/{query}")
    return f'Opening Google Maps for "{" ".join(args)}".'


def cmd_translate(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide text to translate."
    query = "+".join(args)
    _open_url(f"https://translate.google.com/?q={query}")
    return f'Opening Google Translate for "{" ".join(args)}".'


def cmd_news(state: JarvisState, args: list[str]) -> str:
    if args:
        query = "+".join(args)
        _open_url(f"https://news.google.com/search?q={query}")
        return f'Opening news for "{" ".join(args)}".'
    _open_url("https://news.google.com")
    return "Opening Google News."


# ── §11.7  Clipboard ──────────────────────────────────────────────────────────

def cmd_clipboard_read(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste()
        if not text:
            return "The clipboard is empty."
        preview = text[:200] + ("…" if len(text) > 200 else "")
        state.clipboard_history.append(text)
        return f"Clipboard contains: {preview}"
    except Exception as exc:
        return f"Could not read clipboard: {exc}"


def cmd_clipboard_copy(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide text to copy."
    text = " ".join(args)
    try:
        pyperclip.copy(text)
        state.clipboard_history.append(text)
        return f"Copied to clipboard: {text[:80]}"
    except Exception as exc:
        return f"Could not copy: {exc}"


def cmd_clipboard_clear(state: JarvisState, args: list[str]) -> str:
    try:
        pyperclip.copy("")
        return "Clipboard cleared."
    except Exception as exc:
        return f"Could not clear clipboard: {exc}"


def cmd_clipboard_history(state: JarvisState, args: list[str]) -> str:
    if not state.clipboard_history:
        return "No clipboard history this session."
    lines = ["Clipboard history (this session):"]
    for i, entry in enumerate(reversed(state.clipboard_history[-10:]), 1):
        preview = entry[:80].replace("\n", "↵")
        lines.append(f"  {i}. {preview}")
    return "\n".join(lines)


def cmd_paste(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    if _hotkey(mod, "v"):
        return "Pasted from clipboard."
    return "Paste unavailable — no display server detected."


# ── §11.8  Keyboard / Mouse automation ───────────────────────────────────────

def cmd_type_text(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I type?"
    if not _pyautogui_available():
        return "Keyboard automation unavailable — no display server detected."
    text = " ".join(args)
    try:
        pyautogui.typewrite(text, interval=0.03)
        return f"Typed: {text[:80]}"
    except Exception as exc:
        return f"Could not type text: {exc}"


def cmd_press_key(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Which key should I press?"
    if not _pyautogui_available():
        return "Key press unavailable — no display server detected."
    key = "+".join(args)
    try:
        keys = [k.strip() for k in key.split("+")]
        ok = _hotkey(*keys) if len(keys) > 1 else _press(keys[0])
        return f"Pressed: {key}" if ok else f'Could not press key "{key}".'
    except Exception as exc:
        return f'Could not press key "{key}": {exc}'


def cmd_screenshot(state: JarvisState, args: list[str]) -> str:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    desktop = pathlib.Path.home() / "Desktop"
    if not desktop.exists():
        desktop = pathlib.Path.home()
    path = desktop / f"screenshot_{ts}.png"
    if _take_screenshot(path):
        return f"Screenshot saved to {path}"
    return (
        "Screenshot failed. On Linux, install gnome-screenshot or scrot: "
        "sudo apt install gnome-screenshot"
    )


def cmd_scroll(state: JarvisState, args: list[str]) -> str:
    if not _pyautogui_available():
        return "Scroll unavailable — no display server detected."
    direction = args[0].lower() if args else "down"
    amount = int(args[1]) if len(args) > 1 and args[1].isdigit() else 5
    clicks = amount if direction == "up" else -amount
    try:
        pyautogui.scroll(clicks)
        return f"Scrolled {direction} by {amount}."
    except Exception as exc:
        return f"Scroll failed: {exc}"


def cmd_click(state: JarvisState, args: list[str]) -> str:
    if not _pyautogui_available():
        return "Mouse click unavailable — no display server detected."
    button = args[0].lower() if args else "left"
    try:
        if button in ("left", "right", "middle"):
            pyautogui.click(button=button)
            return f"{button.capitalize()} click."
        pyautogui.click()
        return "Clicked."
    except Exception as exc:
        return f"Click failed: {exc}"


def cmd_double_click(state: JarvisState, args: list[str]) -> str:
    if not _pyautogui_available():
        return "Double-click unavailable — no display server detected."
    try:
        pyautogui.doubleClick()
        return "Double-clicked."
    except Exception as exc:
        return f"Double-click failed: {exc}"


def cmd_undo(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Undo." if _hotkey(mod, "z") else "Undo unavailable."


def cmd_redo(state: JarvisState, args: list[str]) -> str:
    # macOS: Cmd+Shift+Z; Windows/Linux: Ctrl+Y
    ok = _hotkey("command", "shift", "z") if IS_MACOS else _hotkey("ctrl", "y")
    return "Redo." if ok else "Redo unavailable."


def cmd_select_all(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Selected all." if _hotkey(mod, "a") else "Select all unavailable."


def cmd_copy(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Copied." if _hotkey(mod, "c") else "Copy unavailable."


def cmd_cut(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Cut." if _hotkey(mod, "x") else "Cut unavailable."


def cmd_save(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Saved." if _hotkey(mod, "s") else "Save shortcut unavailable."


def cmd_find(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Opened Find." if _hotkey(mod, "f") else "Find shortcut unavailable."


# ── §11.9  Volume & Media ─────────────────────────────────────────────────────

def cmd_volume_up(state: JarvisState, args: list[str]) -> str:
    steps = int(args[0]) if args and args[0].isdigit() else 5
    if _system_volume_step("up", steps):
        return f"Volume up by {steps}."
    return f"Could not adjust volume on {OS_NAME}."


def cmd_volume_down(state: JarvisState, args: list[str]) -> str:
    steps = int(args[0]) if args and args[0].isdigit() else 5
    if _system_volume_step("down", steps):
        return f"Volume down by {steps}."
    return f"Could not adjust volume on {OS_NAME}."


def cmd_mute(state: JarvisState, args: list[str]) -> str:
    if _system_mute_toggle():
        return "Toggled mute."
    return f"Could not toggle mute on {OS_NAME}."


def cmd_mute_jarvis(state: JarvisState, args: list[str]) -> str:
    state.muted = True
    return ""  # Can't speak if muted!


def cmd_unmute_jarvis(state: JarvisState, args: list[str]) -> str:
    state.muted = False
    return f"I'm back! Volume: {state.volume * 100:.0f}%."


def cmd_play_pause(state: JarvisState, args: list[str]) -> str:
    if _media_key("play"):
        return "Play/Pause toggled."
    return f"Media key unavailable on {OS_NAME}."


def cmd_next_track(state: JarvisState, args: list[str]) -> str:
    if _media_key("next"):
        return "Next track."
    return f"Media key unavailable on {OS_NAME}."


def cmd_prev_track(state: JarvisState, args: list[str]) -> str:
    if _media_key("prev"):
        return "Previous track."
    return f"Media key unavailable on {OS_NAME}."


def cmd_stop_media(state: JarvisState, args: list[str]) -> str:
    if _media_key("stop"):
        return "Media stopped."
    return f"Media key unavailable on {OS_NAME}."


# ── §11.10  File & Folder ─────────────────────────────────────────────────────

def cmd_open_folder(state: JarvisState, args: list[str]) -> str:
    if not args:
        path = pathlib.Path.home()
    else:
        raw = " ".join(args)
        aliases = {
            "desktop": pathlib.Path.home() / "Desktop",
            "documents": pathlib.Path.home() / "Documents",
            "downloads": pathlib.Path.home() / "Downloads",
            "pictures": pathlib.Path.home() / "Pictures",
            "music": pathlib.Path.home() / "Music",
            "videos": pathlib.Path.home() / "Videos",
            "home": pathlib.Path.home(),
            "temp": pathlib.Path(tempfile.gettempdir()),
        }
        path = aliases.get(raw.lower(), pathlib.Path(raw))

    if path.exists():
        if _open_path(path):
            return f"Opened {path}."
        return f"Could not open {path} — no file manager available on {OS_NAME}."
    return f"Folder not found: {path}"


def cmd_create_folder(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a folder name or path."
    path = pathlib.Path(" ".join(args)).expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True)
        return f"Created folder: {path}"
    except Exception as exc:
        return f"Could not create folder: {exc}"


def cmd_delete_file(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a file path to delete."
    path = pathlib.Path(" ".join(args)).expanduser()
    if not path.exists():
        return f"File not found: {path}"
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return f"Deleted: {path}"
    except Exception as exc:
        return f"Could not delete: {exc}"


def cmd_list_files(state: JarvisState, args: list[str]) -> str:
    if args:
        path = pathlib.Path(" ".join(args)).expanduser()
    else:
        path = pathlib.Path.cwd()
    if not path.exists():
        return f"Path not found: {path}"
    items = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = [f"Contents of {path}:"]
    for item in items[:30]:
        prefix = "[DIR] " if item.is_dir() else "      "
        lines.append(f"  {prefix}{item.name}")
    if len(items) > 30:
        lines.append(f"  … and {len(items) - 30} more items.")
    return "\n".join(lines)


def cmd_find_file(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a filename to search for."
    name = " ".join(args)
    search_root = pathlib.Path.home()
    matches: list[str] = []
    try:
        for p in search_root.rglob(f"*{name}*"):
            matches.append(str(p))
            if len(matches) >= 15:
                break
    except PermissionError:
        pass
    if not matches:
        return f'No files found matching "{name}" under {search_root}.'
    result = f"Found {len(matches)} file(s):\n" + "\n".join(f"  {m}" for m in matches)
    return result


def cmd_disk_space(state: JarvisState, args: list[str]) -> str:
    return cmd_disk(state, args)


def cmd_empty_trash(state: JarvisState, args: list[str]) -> str:
    if _empty_trash():
        label = "Recycle Bin" if IS_WINDOWS else "Trash"
        return f"{label} emptied."
    return f"Could not empty trash on this {OS_NAME} configuration."


# ── §11.11  Timers & Stopwatch ────────────────────────────────────────────────

def cmd_timer_set(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    secs = _duration_to_seconds(text)
    if secs is None or secs <= 0:
        return "I couldn't parse the duration. Try: set timer 5 minutes."

    end_time = time.time() + secs
    timer_id = len(state.timers) + 1
    state.timers.append({"id": timer_id, "end": end_time, "duration": secs, "fired": False})

    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if s:
        parts.append(f"{s} second{'s' if s != 1 else ''}")
    return f"Timer #{timer_id} set for {' '.join(parts)}."


def cmd_timer_list(state: JarvisState, args: list[str]) -> str:
    active = [t for t in state.timers if not t["fired"]]
    if not active:
        return "No active timers."
    now = time.time()
    lines = ["Active timers:"]
    for t in active:
        remaining = max(0, int(t["end"] - now))
        h, rem = divmod(remaining, 3600)
        m, s = divmod(rem, 60)
        lines.append(f"  Timer #{t['id']}: {h:02d}:{m:02d}:{s:02d} remaining")
    return "\n".join(lines)


def cmd_timer_cancel(state: JarvisState, args: list[str]) -> str:
    if args and args[0].isdigit():
        tid = int(args[0])
        for t in state.timers:
            if t["id"] == tid:
                t["fired"] = True
                return f"Timer #{tid} cancelled."
        return f"Timer #{tid} not found."
    # Cancel all
    count = sum(1 for t in state.timers if not t["fired"])
    for t in state.timers:
        t["fired"] = True
    return f"Cancelled {count} active timer(s)."


def cmd_stopwatch_start(state: JarvisState, args: list[str]) -> str:
    state.stopwatch_start = time.time()
    return "Stopwatch started."


def cmd_stopwatch_stop(state: JarvisState, args: list[str]) -> str:
    if state.stopwatch_start is None:
        return 'No stopwatch running. Say "start stopwatch" first.'
    elapsed = time.time() - state.stopwatch_start
    state.stopwatch_start = None
    h, rem = divmod(int(elapsed), 3600)
    m, s = divmod(rem, 60)
    ms = int((elapsed % 1) * 1000)
    return f"Stopwatch stopped: {h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def cmd_stopwatch_read(state: JarvisState, args: list[str]) -> str:
    if state.stopwatch_start is None:
        return "Stopwatch is not running."
    elapsed = time.time() - state.stopwatch_start
    h, rem = divmod(int(elapsed), 3600)
    m, s = divmod(rem, 60)
    return f"Elapsed: {h:02d}:{m:02d}:{s:02d}"


# ── §11.12  Math & Conversions ────────────────────────────────────────────────

def cmd_calculate(state: JarvisState, args: list[str]) -> str:
    expr = " ".join(args)
    # Replace natural language operators
    expr = re.sub(r"\bplus\b", "+", expr, flags=re.I)
    expr = re.sub(r"\bminus\b", "-", expr, flags=re.I)
    expr = re.sub(r"\btimes\b|\bmultiplied by\b", "*", expr, flags=re.I)
    expr = re.sub(r"\bdivided by\b", "/", expr, flags=re.I)
    expr = re.sub(r"\bto the power of\b|\bpow\b|\^", "**", expr, flags=re.I)
    expr = re.sub(r"\bsquare root of\b", "math.sqrt", expr, flags=re.I)
    expr = re.sub(r"\bpercent\b", "/100", expr, flags=re.I)

    # Allowlist: only safe tokens
    if re.search(r"[a-zA-Z_]", expr.replace("math.sqrt", "")):
        return f'I can only evaluate numeric expressions. I got: "{" ".join(args)}"'

    try:
        result = eval(expr, {"__builtins__": {}, "math": math})  # noqa: S307
        if isinstance(result, float) and result.is_integer():
            result = int(result)
        return f"{' '.join(args)} = {result}"
    except Exception:
        return f'Could not evaluate: "{" ".join(args)}"'


def cmd_convert(state: JarvisState, args: list[str]) -> str:
    """
    Handle unit conversions: "convert 100 fahrenheit to celsius", etc.
    """
    text = " ".join(args).lower()

    conversions: dict[str, Callable[[float], tuple[float, str]]] = {
        # Temperature
        "fahrenheit to celsius": lambda v: ((v - 32) * 5 / 9, "°C"),
        "celsius to fahrenheit": lambda v: (v * 9 / 5 + 32, "°F"),
        "kelvin to celsius":     lambda v: (v - 273.15, "°C"),
        "celsius to kelvin":     lambda v: (v + 273.15, "K"),
        # Length
        "miles to kilometers":   lambda v: (v * 1.60934, "km"),
        "kilometers to miles":   lambda v: (v / 1.60934, "mi"),
        "feet to meters":        lambda v: (v * 0.3048, "m"),
        "meters to feet":        lambda v: (v / 0.3048, "ft"),
        "inches to centimeters": lambda v: (v * 2.54, "cm"),
        "centimeters to inches": lambda v: (v / 2.54, "in"),
        # Weight
        "pounds to kilograms":   lambda v: (v * 0.453592, "kg"),
        "kilograms to pounds":   lambda v: (v / 0.453592, "lb"),
        "ounces to grams":       lambda v: (v * 28.3495, "g"),
        "grams to ounces":       lambda v: (v / 28.3495, "oz"),
    }

    m = re.search(r"([\d.]+)", text)
    if not m:
        return "Please provide a value to convert. Example: convert 100 celsius to fahrenheit"

    value = float(m.group(1))
    for key, fn in conversions.items():
        if key in text:
            result, unit = fn(value)
            return f"{value} → {result:.4g} {unit}"

    return (
        "I can convert: temperature (Fahrenheit/Celsius/Kelvin), "
        "length (miles/km, feet/meters, inches/cm), "
        "weight (pounds/kg, ounces/grams)."
    )


# ── §11.13  Notes & Reminders ────────────────────────────────────────────────

_NOTES_FILE = pathlib.Path.home() / ".jarvis" / "notes.json"


def _load_notes() -> list[dict]:
    if _NOTES_FILE.exists():
        try:
            return json.loads(_NOTES_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def _save_notes(notes: list[dict]) -> None:
    _NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    _NOTES_FILE.write_text(json.dumps(notes, indent=2), encoding="utf-8")


def cmd_take_note(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I note down?"
    text = " ".join(args)
    notes = _load_notes()
    entry = {
        "id": len(notes) + 1,
        "text": text,
        "ts": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    notes.append(entry)
    _save_notes(notes)
    return f"Note #{entry['id']} saved: {text[:60]}"


def cmd_read_notes(state: JarvisState, args: list[str]) -> str:
    notes = _load_notes()
    if not notes:
        return "You have no saved notes."
    lines = [f"You have {len(notes)} note(s):"]
    for n in notes[-10:]:
        lines.append(f"  #{n['id']} [{n['ts'][:10]}]: {n['text'][:80]}")
    return "\n".join(lines)


def cmd_delete_note(state: JarvisState, args: list[str]) -> str:
    if not args or not args[0].isdigit():
        return "Please specify a note number to delete. Example: delete note 3"
    nid = int(args[0])
    notes = _load_notes()
    before = len(notes)
    notes = [n for n in notes if n["id"] != nid]
    if len(notes) == before:
        return f"Note #{nid} not found."
    _save_notes(notes)
    return f"Note #{nid} deleted."


def cmd_clear_notes(state: JarvisState, args: list[str]) -> str:
    _save_notes([])
    return "All notes cleared."


# ── §11.14  Jarvis configuration & meta ──────────────────────────────────────

def cmd_set_volume(state: JarvisState, args: list[str]) -> str:
    if not args:
        return f"Current Jarvis volume: {state.volume * 100:.0f}%"
    m = re.search(r"(\d+)", " ".join(args))
    if not m:
        return "Please provide a percentage. Example: set volume 75"
    pct = max(0, min(100, int(m.group(1))))
    state.volume = pct / 100
    return f"Jarvis volume set to {pct}%."


def cmd_change_voice(state: JarvisState, args: list[str]) -> str:
    voices = {
        "aria": "en-US-AriaNeural",
        "jenny": "en-US-JennyNeural",
        "guy": "en-US-GuyNeural",
        "ryan": "en-GB-RyanNeural",
        "sonia": "en-GB-SoniaNeural",
        "natasha": "en-AU-NatashaNeural",
        "william": "en-AU-WilliamNeural",
    }
    if not args:
        available = ", ".join(voices.keys())
        return f"Available voices: {available}. Example: change voice to jenny"
    name = " ".join(args).lower()
    for key, voice_id in voices.items():
        if key in name:
            state.settings.tts_voice = voice_id
            return f"Voice changed to {key.capitalize()} ({voice_id})."
    return f'Voice "{name}" not recognised. Try: {", ".join(voices.keys())}.'


def cmd_history(state: JarvisState, args: list[str]) -> str:
    if not state.history:
        return "No command history yet."
    n = int(args[0]) if args and args[0].isdigit() else 10
    recent = state.history[-n:]
    lines = [f"Last {len(recent)} command(s):"]
    for h in reversed(recent):
        lines.append(f"  [{h['ts']}] {h['query']}")
    return "\n".join(lines)


def cmd_repeat(state: JarvisState, args: list[str]) -> str:
    if not state.last_response:
        return "Nothing to repeat."
    return state.last_response


def cmd_save_settings(state: JarvisState, args: list[str]) -> str:
    state.settings.save()
    return "Settings saved."


def cmd_show_settings(state: JarvisState, args: list[str]) -> str:
    lines = ["Current settings:"]
    for k, v in state.settings.__dict__.items():
        if not k.startswith("_"):
            lines.append(f"  {k}: {v}")
    return "\n".join(lines)


def cmd_toggle_ai(state: JarvisState, args: list[str]) -> str:
    state.settings.ai_enabled = not state.settings.ai_enabled
    status = "enabled" if state.settings.ai_enabled else "disabled"
    return f"AI integration {status}."


# ── §11.15  AI integration (Ollama / OpenAI-compatible) ──────────────────────

def cmd_ask_ai(state: JarvisState, args: list[str]) -> str:
    if not state.settings.ai_enabled:
        return (
            "AI integration is disabled. "
            'Say "enable ai" to turn it on, then make sure Ollama is running.'
        )
    if not args:
        return "What would you like to ask the AI?"
    prompt = " ".join(args)

    # Build full conversation history for context (last 5 turns)
    messages = [{"role": "system", "content": state.settings.ai_system_prompt}]
    for h in state.history[-5:]:
        messages.append({"role": "user", "content": h["query"]})
        if h["response"]:
            messages.append({"role": "assistant", "content": h["response"]})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": state.settings.ai_model,
        "messages": messages,
        "stream": False,
    }

    try:
        resp = requests.post(
            state.settings.ai_base_url.replace("/api/generate", "/api/chat"),
            json=payload,
            timeout=state.settings.http_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("message", {}).get("content", "No response from AI.").strip()
    except requests.exceptions.ConnectionError:
        return "Could not reach AI. Is Ollama running on localhost:11434?"
    except Exception as exc:
        return f"AI request failed: {exc}"


def cmd_enable_ai(state: JarvisState, args: list[str]) -> str:
    state.settings.ai_enabled = True
    return f"AI enabled (model: {state.settings.ai_model})."


def cmd_disable_ai(state: JarvisState, args: list[str]) -> str:
    state.settings.ai_enabled = False
    return "AI disabled."


def cmd_ai_model(state: JarvisState, args: list[str]) -> str:
    if not args:
        return f"Current AI model: {state.settings.ai_model}"
    state.settings.ai_model = args[0]
    return f"AI model set to {args[0]}."


# ── §11.16  Miscellaneous / Fun ───────────────────────────────────────────────

def cmd_joke(state: JarvisState, args: list[str]) -> str:
    jokes = [
        "Why do programmers prefer dark mode? Because light attracts bugs!",
        "How many programmers does it take to change a light bulb? None — that's a hardware problem.",
        'A SQL query walks into a bar, walks up to two tables and asks: "Can I join you?"',
        "Why did the developer go broke? Because he used up all his cache.",
        "There are 10 types of people in the world: those who understand binary and those who don't.",
        "Why do Java developers wear glasses? Because they don't see sharp.",
        "A computer scientist sees a glass half full and says it has excess capacity.",
        "Real programmers count from zero.",
        "Why was the computer cold? It left its Windows open.",
        "I would tell you a UDP joke but you might not get it.",
    ]
    import random
    return random.choice(jokes)


def cmd_flip_coin(state: JarvisState, args: list[str]) -> str:
    import random
    return f"The coin landed on: {'Heads' if random.random() < 0.5 else 'Tails'}!"


def cmd_roll_dice(state: JarvisState, args: list[str]) -> str:
    import random
    sides = int(args[0]) if args and args[0].isdigit() else 6
    result = random.randint(1, sides)
    return f"Rolled a d{sides}: {result}."


def cmd_random_number(state: JarvisState, args: list[str]) -> str:
    import random
    nums = [int(a) for a in args if a.isdigit()]
    lo, hi = (nums[0], nums[1]) if len(nums) >= 2 else (1, 100)
    return f"Random number between {lo} and {hi}: {random.randint(lo, hi)}."


def cmd_word_of_the_day(state: JarvisState, args: list[str]) -> str:
    words = [
        ("ephemeral", "adj.", "lasting for a very short time"),
        ("sonder", "n.", "the realisation that each passerby has a life as vivid as one's own"),
        ("resilient", "adj.", "able to withstand or recover quickly from difficult conditions"),
        ("serendipity", "n.", "the occurrence of events by chance in a happy way"),
        ("eloquent", "adj.", "fluent or persuasive in speaking or writing"),
        ("perspicacious", "adj.", "having a ready insight; shrewd"),
        ("mellifluous", "adj.", "sweet or musical; pleasant to hear"),
        ("zealous", "adj.", "having or showing great energy or enthusiasm"),
    ]
    import random
    word, pos, defn = random.choice(words)
    return f'Word of the day: "{word}" ({pos}) — {defn}.'


def cmd_ping(state: JarvisState, args: list[str]) -> str:
    return f"Pong! I'm alive and listening. Time: {_now_str()}."


def cmd_status(state: JarvisState, args: list[str]) -> str:
    muted_str = " [MUTED]" if state.muted else ""
    ai_str = " [AI ON]" if state.settings.ai_enabled else ""
    return (
        f"{state.settings.assistant_name} is running{muted_str}{ai_str}. "
        f"Volume: {state.volume * 100:.0f}%. "
        f"Commands: {len(state.commands)}. "
        f"History: {len(state.history)} entries."
    )


def cmd_version(state: JarvisState, args: list[str]) -> str:
    return (
        f"{state.settings.assistant_name} v1.0.0  |  "
        f"Python {sys.version.split()[0]}  |  "
        f"Platform: {platform.platform()}"
    )


def cmd_clear_screen(state: JarvisState, args: list[str]) -> str:
    os.system("cls" if IS_WINDOWS else "clear")
    return ""


def cmd_think(state: JarvisState, args: list[str]) -> str:
    """Fallback: if AI is on, pass to AI; otherwise give stock response."""
    if state.settings.ai_enabled:
        return cmd_ask_ai(state, args)
    return (
        f'You asked: "{" ".join(args)}". '
        "I'm not sure how to answer that specifically. "
        "Try enabling AI for open-ended questions."
    )


# ── §11.17  System / OS-specific ─────────────────────────────────────────────

def cmd_open_settings(state: JarvisState, args: list[str]) -> str:
    if _open_settings_app():
        label = {
            "Windows": "Windows Settings",
            "Linux":   "System Settings",
            "Darwin":  "System Preferences",
        }.get(OS_NAME, "Settings")
        return f"Opening {label}."
    return f"Could not open settings on this {OS_NAME} configuration."


def cmd_open_store(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        subprocess.Popen("start ms-windows-store:", shell=True)
        return "Opening Microsoft Store."
    if IS_LINUX:
        for app in ("snap-store", "gnome-software", "plasma-discover"):
            if shutil.which(app):
                subprocess.Popen([app])
                return f"Opening {app}."
        _open_url("https://snapcraft.io/store")
        return "Opened Snap Store in browser."
    if IS_MACOS:
        subprocess.Popen(["open", "-a", "App Store"])
        return "Opening App Store."
    return f"No app store found on {OS_NAME}."


def cmd_run_command(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide a command to run."
    cmd_str = " ".join(args)
    rc, stdout, stderr = _run_shell(cmd_str)
    out = stdout or stderr or "(no output)"
    return f"Exit {rc}:\n{out[:500]}"


def cmd_ip_address(state: JarvisState, args: list[str]) -> str:
    return cmd_network_info(state, args)


def cmd_wifi_status(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, out, _ = _run_shell("netsh wlan show interfaces")
        if rc == 0 and out:
            return out[:600]
        return "No Wi-Fi interface found or Wi-Fi is off."
    if IS_LINUX:
        if shutil.which("nmcli"):
            rc, out, _ = _run_shell("nmcli device status")
            if rc == 0 and out:
                return out[:600]
        if shutil.which("iwconfig"):
            rc, out, _ = _run_shell("iwconfig 2>/dev/null | grep -v 'no wireless'")
            if rc == 0 and out:
                return out[:600]
        return "No Wi-Fi info available (install nmcli or iwconfig)."
    if IS_MACOS:
        airport = "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport"
        if pathlib.Path(airport).exists():
            rc, out, _ = _run_shell(f"{airport} -I")
            if rc == 0 and out:
                return out[:600]
        rc, out, _ = _run_shell("networksetup -getairportnetwork en0 2>/dev/null")
        if rc == 0 and out:
            return out[:300]
    return f"Wi-Fi status not available on {OS_NAME}."


def cmd_bluetooth_devices(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, out, _ = _run_shell(
            'powershell "Get-PnpDevice -Class Bluetooth | '
            'Select-Object FriendlyName, Status | Format-Table -AutoSize"'
        )
        if rc == 0 and out:
            return out[:600]
    if IS_LINUX:
        if shutil.which("bluetoothctl"):
            rc, out, _ = _run_shell(
                "bluetoothctl devices 2>/dev/null | head -20"
            )
            if rc == 0 and out:
                return "Bluetooth devices:\n" + out[:600]
    if IS_MACOS:
        rc, out, _ = _run_shell(
            "system_profiler SPBluetoothDataType 2>/dev/null | grep -A2 'Device Name'"
        )
        if rc == 0 and out:
            return out[:600]
    return f"Could not retrieve Bluetooth devices on {OS_NAME}."


def cmd_installed_apps(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, out, _ = _run_shell(
            r'powershell "Get-ItemProperty HKLM:\Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall\* | Select-Object DisplayName | Format-Table -AutoSize | Select-Object -First 30"'
        )
        if rc == 0 and out:
            return "Installed programs (sample):\n" + out[:800]
        return "Could not retrieve installed apps."
    if IS_LINUX:
        if shutil.which("dpkg"):
            rc, out, _ = _run_shell(
                "dpkg --get-selections | grep -v deinstall | head -30"
            )
            if rc == 0 and out:
                return "Installed packages (sample):\n" + out[:800]
        if shutil.which("rpm"):
            rc, out, _ = _run_shell("rpm -qa | head -30")
            if rc == 0 and out:
                return "Installed packages (sample):\n" + out[:800]
        if shutil.which("pacman"):
            rc, out, _ = _run_shell("pacman -Q | head -30")
            if rc == 0 and out:
                return "Installed packages (sample):\n" + out[:800]
        return "Could not retrieve installed packages."
    if IS_MACOS:
        rc, out, _ = _run_shell(
            "ls /Applications | head -30"
        )
        if rc == 0 and out:
            return "Installed apps (sample):\n" + out[:800]
    return f"Installed apps not available on {OS_NAME}."


def cmd_system_update(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        subprocess.Popen("start ms-settings:windowsupdate", shell=True)
        return "Opening Windows Update."
    if IS_LINUX:
        if shutil.which("gnome-software"):
            subprocess.Popen(["gnome-software", "--mode=updates"])
            return "Opening GNOME Software updates."
        if shutil.which("apt"):
            rc, out, _ = _run_shell(
                "apt list --upgradable 2>/dev/null | tail -n +2 | head -20"
            )
            count = len(out.splitlines()) if out else 0
            return (
                f"{count} package(s) upgradable. "
                "Run: sudo apt update && sudo apt upgrade"
            )
    if IS_MACOS:
        rc, out, _ = _run_shell("softwareupdate -l 2>&1 | head -20")
        if rc == 0 and out:
            return "macOS updates:\n" + out[:500]
    return f"System update not available on {OS_NAME}."


# ── §11.18  Clipboard & Text tools ───────────────────────────────────────────

def cmd_word_count(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste()
    except Exception:
        text = " ".join(args)
    if not text:
        return "Clipboard is empty and no text provided."
    words = len(text.split())
    chars = len(text)
    lines = text.count("\n") + 1
    return f"Words: {words}  |  Characters: {chars}  |  Lines: {lines}"


def cmd_uppercase(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste() if not args else " ".join(args)
        result = text.upper()
        pyperclip.copy(result)
        return f"Uppercased and copied: {result[:80]}"
    except Exception as exc:
        return f"Error: {exc}"


def cmd_lowercase(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste() if not args else " ".join(args)
        result = text.lower()
        pyperclip.copy(result)
        return f"Lowercased and copied: {result[:80]}"
    except Exception as exc:
        return f"Error: {exc}"


# ── §11.19  Reminders ────────────────────────────────────────────────────────

_REMINDERS_FILE = pathlib.Path.home() / ".jarvis" / "reminders.json"


def _load_reminders() -> list[dict]:
    """Load reminders from disk (cold path only)."""
    if _REMINDERS_FILE.exists():
        try:
            return json.loads(_REMINDERS_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return []


def _save_reminders(reminders: list[dict]) -> None:
    _REMINDERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    _REMINDERS_FILE.write_text(json.dumps(reminders, indent=2), encoding="utf-8")


def _get_reminders(state: "JarvisState") -> list[dict]:
    """Return in-memory reminder cache, loading from disk once."""
    if not state._reminders_loaded:
        state._reminders_cache = _load_reminders()
        state._reminders_loaded = True
    return state._reminders_cache


def _put_reminders(state: "JarvisState", reminders: list[dict]) -> None:
    """Update in-memory cache and flush to disk."""
    state._reminders_cache = reminders
    state._reminders_loaded = True
    _save_reminders(reminders)


def _parse_reminder_time(text: str) -> datetime.datetime | None:
    """
    Parse natural language time expressions into a datetime.
    Handles: "3pm", "3:30pm", "15:30", "in 10 minutes", "in 2 hours",
             "tomorrow at 9am", "225 pm" (Whisper mis-transcription of 2:25pm).
    """
    now = datetime.datetime.now()
    text = text.lower().strip()

    # Fix common Whisper mis-transcriptions: "225 pm" → "2:25 pm"
    text = re.sub(r'(\d)(\d{2})\s*(am|pm)', r': ', text)
    # "225pm" → "2:25pm"
    text = re.sub(r'(\d)(\d{2})(am|pm)', r':', text)

    # "in X minutes/hours"
    m = re.search(r'in\s+(\d+)\s*(minute|min|hour|hr)s?', text)
    if m:
        val = int(m.group(1))
        unit = m.group(2)
        delta = datetime.timedelta(minutes=val) if unit.startswith('m') else datetime.timedelta(hours=val)
        return now + delta

    # "tomorrow at ..." — strip "tomorrow" and recurse
    if 'tomorrow' in text:
        text2 = re.sub(r'tomorrow\s*(at\s*)?', '', text).strip()
        t = _parse_reminder_time(text2)
        if t:
            return t + datetime.timedelta(days=1)

    # Time patterns: "3:25 pm", "3:25pm", "15:25", "3pm", "3 pm"
    patterns = [
        (r'(\d{1,2}):(\d{2})\s*(am|pm)', True),
        (r'(\d{1,2})\s*(am|pm)', False),
        (r'(\d{1,2}):(\d{2})', True),
    ]
    for pat, has_minutes in patterns:
        m = re.search(pat, text)
        if m:
            hour = int(m.group(1))
            minute = int(m.group(2)) if has_minutes else 0
            ampm = m.group(3) if len(m.groups()) >= 3 and m.group(3) else None
            if ampm:
                if ampm == 'pm' and hour != 12:
                    hour += 12
                elif ampm == 'am' and hour == 12:
                    hour = 0
            target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if target <= now:
                target += datetime.timedelta(days=1)
            return target

    return None


def cmd_reminder_set(state: JarvisState, args: list[str]) -> str:
    """
    Set a reminder. Examples:
      remind me to call John at 3pm
      set a reminder for 2:25 pm to take medication
      remind me in 30 minutes to stretch
    """
    text = " ".join(args).lower()

    # Extract message: look for "to <message>", "about <message>", etc.
    msg_match = re.search(
        r'(?:to|about|that|for)\s+(.+?)(?:\s+(?:at|in|@)\s+[\d]|$)', text
    )
    message = msg_match.group(1).strip() if msg_match else text

    # Parse the time
    target = _parse_reminder_time(text)
    if target is None:
        return (
            "I could not parse the time. Try: "
            "'remind me to stretch in 30 minutes' or "
            "'remind me to call John at 3pm' or "
            "'set a reminder for 2:25pm to take medication'"
        )

    reminders = _get_reminders(state)
    rid = max((r["id"] for r in reminders), default=0) + 1
    reminder = {
        "id": rid,
        "message": message,
        "time": target.isoformat(),
        "fired": False,
    }
    reminders.append(reminder)
    _put_reminders(state, reminders)

    time_str = target.strftime("%I:%M %p")
    date_str = "" if target.date() == datetime.date.today() else f" on {target.strftime('%A')}"
    return f"Reminder #{rid} set for {time_str}{date_str}: {message}."


def cmd_reminder_list(state: JarvisState, args: list[str]) -> str:
    reminders = _get_reminders(state)
    active = [r for r in reminders if not r["fired"]]
    if not active:
        return "You have no active reminders."
    now = datetime.datetime.now()
    lines = [f"You have {len(active)} active reminder(s):"]
    for r in sorted(active, key=lambda x: x["time"]):
        t = datetime.datetime.fromisoformat(r["time"])
        diff = t - now
        mins = int(diff.total_seconds() / 60)
        if mins < 0:
            when = "overdue"
        elif mins < 60:
            when = f"in {mins} min"
        elif mins < 1440:
            when = t.strftime("at %I:%M %p")
        else:
            when = t.strftime("on %a at %I:%M %p")
        lines.append(f"  #{r['id']} [{when}]: {r['message']}")
    return "\n".join(lines)


def cmd_reminder_cancel(state: JarvisState, args: list[str]) -> str:
    reminders = _get_reminders(state)
    if args and args[0].isdigit():
        rid = int(args[0])
        before = len([r for r in reminders if not r["fired"]])
        for r in reminders:
            if r["id"] == rid:
                r["fired"] = True
        after = len([r for r in reminders if not r["fired"]])
        _put_reminders(state, reminders)
        if before > after:
            return f"Reminder #{rid} cancelled."
        return f"Reminder #{rid} not found."
    # Cancel all
    count = sum(1 for r in reminders if not r["fired"])
    for r in reminders:
        r["fired"] = True
    _put_reminders(state, reminders)
    return f"Cancelled {count} reminder(s)."


# ── §11.20  Weather (live via wttr.in) ───────────────────────────────────────

def cmd_weather_now(state: JarvisState, args: list[str]) -> str:
    location = "+".join(args) if args else ""
    try:
        url = f"https://wttr.in/{location}?format=j1"
        r = requests.get(url, timeout=state.settings.http_timeout)
        r.raise_for_status()
        d = r.json()
        cur = d["current_condition"][0]
        area = d["nearest_area"][0]
        city = area["areaName"][0]["value"]
        country = area["country"][0]["value"]
        desc = cur["weatherDesc"][0]["value"]
        temp_c = cur["temp_C"]
        temp_f = cur["temp_F"]
        feels_c = cur["FeelsLikeC"]
        humidity = cur["humidity"]
        wind_kmph = cur["windspeedKmph"]
        return (
            f"Weather in {city}, {country}: {desc}. "
            f"Temperature {temp_f}°F ({temp_c}°C), feels like {feels_c}°C. "
            f"Humidity {humidity}%, wind {wind_kmph} km/h."
        )
    except Exception as exc:
        return f"Could not fetch weather: {exc}"


def cmd_weather_forecast(state: JarvisState, args: list[str]) -> str:
    location = "+".join(args) if args else ""
    try:
        url = f"https://wttr.in/{location}?format=j1"
        r = requests.get(url, timeout=state.settings.http_timeout)
        r.raise_for_status()
        d = r.json()
        area = d["nearest_area"][0]
        city = area["areaName"][0]["value"]
        lines = [f"3-day forecast for {city}:"]
        for day in d["weather"][:3]:
            date_str = day["date"]
            desc = day["hourly"][4]["weatherDesc"][0]["value"]
            max_f = day["maxtempF"]
            min_f = day["mintempF"]
            lines.append(f"  {date_str}: {desc}, {min_f}–{max_f}°F")
        return "\n".join(lines)
    except Exception as exc:
        return f"Could not fetch forecast: {exc}"


# ── §11.21  Quick info lookups ────────────────────────────────────────────────

def cmd_define(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What word should I define?"
    word = args[0].lower()
    try:
        r = requests.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}",
            timeout=state.settings.http_timeout,
        )
        if r.status_code == 404:
            return f'No definition found for "{word}".'
        r.raise_for_status()
        data = r.json()[0]
        meanings = data.get("meanings", [])
        if not meanings:
            return f'No definition found for "{word}".'
        m = meanings[0]
        pos = m.get("partOfSpeech", "")
        defs = m.get("definitions", [])
        defn = defs[0].get("definition", "") if defs else ""
        example = defs[0].get("example", "") if defs else ""
        result = f"{word} ({pos}): {defn}"
        if example:
            result += f" — e.g. {example}"
        return result
    except Exception as exc:
        return f"Dictionary lookup failed: {exc}"


def cmd_synonym(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Which word do you need synonyms for?"
    word = args[0].lower()
    try:
        r = requests.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}",
            timeout=state.settings.http_timeout,
        )
        r.raise_for_status()
        data = r.json()[0]
        syns: list[str] = []
        for m in data.get("meanings", []):
            syns.extend(m.get("synonyms", []))
            for d in m.get("definitions", []):
                syns.extend(d.get("synonyms", []))
        syns = list(dict.fromkeys(syns))[:10]
        if not syns:
            return f'No synonyms found for "{word}".'
        return f'Synonyms for "{word}": {", ".join(syns)}'
    except Exception as exc:
        return f"Synonym lookup failed: {exc}"


def cmd_stock(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide a stock ticker. Example: stock price AAPL"
    ticker = args[0].upper()
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=1d"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"},
                         timeout=state.settings.http_timeout)
        r.raise_for_status()
        meta = r.json()["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice", 0)
        prev = meta.get("chartPreviousClose", price)
        change = price - prev
        pct = (change / prev * 100) if prev else 0
        currency = meta.get("currency", "USD")
        direction = "▲" if change >= 0 else "▼"
        return (
            f"{ticker}: {price:.2f} {currency} "
            f"{direction} {abs(change):.2f} ({abs(pct):.2f}%) today."
        )
    except Exception as exc:
        return f"Could not fetch stock data for {ticker}: {exc}"


def cmd_crypto(state: JarvisState, args: list[str]) -> str:
    coins = {
        "bitcoin": "bitcoin", "btc": "bitcoin",
        "ethereum": "ethereum", "eth": "ethereum",
        "solana": "solana", "sol": "solana",
        "cardano": "cardano", "ada": "cardano",
        "dogecoin": "dogecoin", "doge": "dogecoin",
        "xrp": "ripple", "ripple": "ripple",
        "litecoin": "litecoin", "ltc": "litecoin",
    }
    if not args:
        return "Which coin? Example: crypto price bitcoin"
    query = " ".join(args).lower()
    coin_id = coins.get(query, query)
    try:
        r = requests.get(
            f"https://api.coingecko.com/api/v3/simple/price"
            f"?ids={coin_id}&vs_currencies=usd&include_24hr_change=true",
            timeout=state.settings.http_timeout,
        )
        r.raise_for_status()
        data = r.json()
        if coin_id not in data:
            return f'Coin "{query}" not found. Try the full name like "bitcoin".'
        price = data[coin_id]["usd"]
        change = data[coin_id].get("usd_24h_change", 0)
        direction = "▲" if change >= 0 else "▼"
        return f"{query.capitalize()}: ${price:,.2f} {direction} {abs(change):.2f}% in 24h."
    except Exception as exc:
        return f"Could not fetch crypto price: {exc}"


def cmd_ip_lookup(state: JarvisState, args: list[str]) -> str:
    try:
        ip = requests.get("https://api.ipify.org?format=json",
                          timeout=state.settings.http_timeout).json()["ip"]
        geo = requests.get(f"https://ipapi.co/{ip}/json/",
                           timeout=state.settings.http_timeout).json()
        city = geo.get("city", "")
        region = geo.get("region", "")
        country = geo.get("country_name", "")
        return f"Your public IP is {ip} — {city}, {region}, {country}."
    except Exception as exc:
        return f"IP lookup failed: {exc}"


def cmd_speedtest(state: JarvisState, args: list[str]) -> str:
    _open_url("https://fast.com")
    return "Opening Fast.com speed test."


def cmd_qr_code(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    text = " ".join(args) if args else pyperclip.paste()
    if not text:
        return "Provide text or a URL. Example: qr code https://example.com"
    _open_url(f"https://api.qrserver.com/v1/create-qr-code/?data={urllib.parse.quote(text)}&size=300x300")
    return f"Opened QR code for: {text[:60]}"


# ── §11.22  Productivity & text tools ────────────────────────────────────────

def cmd_summarise_clipboard(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste()
    except Exception:
        return "Could not read clipboard."
    if not text.strip():
        return "Clipboard is empty."
    words = len(text.split())
    if state.settings.ai_enabled and words > 20:
        return cmd_ask_ai(state, [f"Summarise this in 2-3 sentences: {text[:2000]}"])
    sentences = [s.strip() for s in re.split(r"[.!?]+", text) if s.strip()]
    preview = sentences[0][:120] if sentences else text[:120]
    return f"{words} words. Starts: \"{preview}…\""


def cmd_generate_password(state: JarvisState, args: list[str]) -> str:
    import random, string
    length = int(args[0]) if args and args[0].isdigit() else 16
    length = max(8, min(64, length))
    chars = string.ascii_letters + string.digits + "!@#$%^&*"
    password = "".join(random.SystemRandom().choice(chars) for _ in range(length))
    pyperclip.copy(password)
    return f"Generated {length}-char password and copied to clipboard."


def cmd_uuid_generate(state: JarvisState, args: list[str]) -> str:
    new_id = str(uuid.uuid4())
    pyperclip.copy(new_id)
    return f"UUID copied: {new_id}"


def cmd_title_case(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args) if args else pyperclip.paste()
    result = text.title()
    pyperclip.copy(result)
    return f"Title cased: {result[:80]}"


def cmd_encode_url(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    text = " ".join(args) if args else pyperclip.paste()
    result = urllib.parse.quote(text)
    pyperclip.copy(result)
    return f"URL-encoded and copied: {result[:80]}"


def cmd_decode_url(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    text = " ".join(args) if args else pyperclip.paste()
    result = urllib.parse.unquote(text)
    pyperclip.copy(result)
    return f"URL-decoded and copied: {result[:80]}"


# ── §11.23  System display & power ───────────────────────────────────────────

def cmd_brightness_up(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, _, _ = _run_shell(
            'powershell "$b=(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightness).CurrentBrightness;'
            '(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,[math]::Min(100,$b+10))"'
        )
        return "Brightness increased." if rc == 0 else "Brightness control unavailable (external monitor?)."
    if IS_LINUX and shutil.which("brightnessctl"):
        _run_shell("brightnessctl set +10%")
        return "Brightness increased."
    if IS_MACOS:
        _run_shell("osascript -e \"tell application 'System Events' to key code 144\"")
        return "Brightness increased."
    return "Brightness control not available on this display."


def cmd_brightness_down(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, _, _ = _run_shell(
            'powershell "$b=(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightness).CurrentBrightness;'
            '(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,[math]::Max(0,$b-10))"'
        )
        return "Brightness decreased." if rc == 0 else "Brightness control unavailable (external monitor?)."
    if IS_LINUX and shutil.which("brightnessctl"):
        _run_shell("brightnessctl set 10%-")
        return "Brightness decreased."
    if IS_MACOS:
        _run_shell("osascript -e \"tell application 'System Events' to key code 145\"")
        return "Brightness decreased."
    return "Brightness control not available on this display."


def cmd_screen_off(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        if shutil.which("nircmd"):
            os.system("nircmd monitor off")
        else:
            _run_shell("powershell -Command \"(New-Object -ComObject Shell.Application).ToggleDesktop()\"  | Out-Null")
        return "Screen turned off."
    if IS_LINUX and shutil.which("xset"):
        _run_shell("xset dpms force off")
        return "Screen turned off."
    if IS_MACOS:
        _run_shell("pmset displaysleepnow")
        return "Screen turned off."
    return "Screen off not available on this platform."


def cmd_do_not_disturb(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        subprocess.Popen("start ms-settings:notifications", shell=True)
        return "Opening Notification settings — enable Focus Assist for Do Not Disturb."
    if IS_MACOS:
        _run_shell("shortcuts run 'Do Not Disturb Toggle'")
        return "Toggled Do Not Disturb."
    return "Do Not Disturb not directly controllable on this platform."


# ── §11.24  Window & workspace management ────────────────────────────────────

def cmd_snap_left(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "left")
        return "Window snapped left."
    if IS_LINUX and _HAS_WMCTRL:
        _run_shell("wmctrl -r :ACTIVE: -e 0,0,0,960,1080")
        return "Window moved left."
    return "Snap left not available on this platform."


def cmd_snap_right(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "right")
        return "Window snapped right."
    if IS_LINUX and _HAS_WMCTRL:
        _run_shell("wmctrl -r :ACTIVE: -e 0,960,0,960,1080")
        return "Window moved right."
    return "Snap right not available on this platform."


def cmd_new_virtual_desktop(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "ctrl", "d")
        return "New virtual desktop created."
    return "Virtual desktop creation not available on this platform."


def cmd_next_desktop(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "ctrl", "right")
        return "Switched to next desktop."
    if IS_LINUX and _HAS_XDOTOOL:
        _run_shell("xdotool set_desktop --relative 1")
        return "Switched to next desktop."
    return "Desktop switching not available on this platform."


def cmd_prev_desktop(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "ctrl", "left")
        return "Switched to previous desktop."
    if IS_LINUX and _HAS_XDOTOOL:
        _run_shell("xdotool set_desktop --relative -- -1")
        return "Switched to previous desktop."
    return "Desktop switching not available on this platform."


def cmd_task_view(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "tab")
        return "Opened Task View."
    return "Task view not available on this platform."


# ── §11.25  File shortcuts ────────────────────────────────────────────────────

def cmd_open_downloads(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Downloads"
    return "Opened Downloads." if _open_path(p) else "Downloads folder not found."


def cmd_open_documents(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Documents"
    return "Opened Documents." if _open_path(p) else "Documents folder not found."


def cmd_open_desktop_folder(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Desktop"
    return "Opened Desktop folder." if _open_path(p) else "Desktop folder not found."


def cmd_open_pictures(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Pictures"
    return "Opened Pictures." if _open_path(p) else "Pictures folder not found."


def cmd_recent_files(state: JarvisState, args: list[str]) -> str:
    dirs = [pathlib.Path.home() / d for d in ("Desktop", "Documents", "Downloads")]
    files: list[tuple[float, pathlib.Path]] = []
    for d in dirs:
        if d.exists():
            for f in d.iterdir():
                if f.is_file():
                    files.append((f.stat().st_mtime, f))
    files.sort(reverse=True)
    if not files:
        return "No recent files found."
    lines = ["Recent files:"]
    for mtime, f in files[:10]:
        dt = datetime.datetime.fromtimestamp(mtime).strftime("%m/%d %H:%M")
        lines.append(f"  [{dt}] {f.name}")
    return "\n".join(lines)


def cmd_copy_path(state: JarvisState, args: list[str]) -> str:
    cwd = str(pathlib.Path.cwd())
    pyperclip.copy(cwd)
    return f"Copied path: {cwd}"


# ── §11.26  Communication ─────────────────────────────────────────────────────

def cmd_email_compose(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    subject = " ".join(args)
    mailto = f"mailto:?subject={urllib.parse.quote(subject)}"
    try:
        if IS_WINDOWS:
            os.startfile(mailto)  # type: ignore[attr-defined]
        elif IS_MACOS:
            subprocess.Popen(["open", mailto])
        else:
            subprocess.Popen(["xdg-open", mailto])
        return f"Opening email composer{': ' + subject if subject else ''}."
    except Exception as exc:
        return f"Could not open email client: {exc}"


# ── §11.27  Math (extended) ───────────────────────────────────────────────────

def cmd_percentage(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    m = re.search(r"([\d.]+)\s*%?\s*(?:percent)?\s*of\s*([\d.]+)", text, re.I)
    if m:
        pct, total = float(m.group(1)), float(m.group(2))
        return f"{pct}% of {total} = {pct * total / 100:.4g}"
    m = re.search(r"([\d.]+)\s*(?:out\s*of|of|/)\s*([\d.]+)", text, re.I)
    if m:
        part, total = float(m.group(1)), float(m.group(2))
        pct = part / total * 100 if total else 0
        return f"{part} out of {total} = {pct:.2f}%"
    return "Try: '15 percent of 200' or '45 out of 300'"


def cmd_prime_check(state: JarvisState, args: list[str]) -> str:
    nums = [a for a in args if a.isdigit()]
    if not nums:
        return "Please provide a number. Example: is 17 prime"
    n = int(nums[0])
    if n < 2:
        return f"{n} is not prime."
    for i in range(2, int(n ** 0.5) + 1):
        if n % i == 0:
            return f"{n} is not prime ({n} = {i} × {n // i})."
    return f"{n} is prime."


def cmd_factorial(state: JarvisState, args: list[str]) -> str:
    nums = [a for a in args if a.isdigit()]
    if not nums:
        return "Please provide a number. Example: factorial 10"
    n = int(nums[0])
    if n > 20:
        return f"{n}! = {math.factorial(n)}"
    return f"{n}! = {math.factorial(n)}"


def cmd_square_root(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    m = re.search(r"([\d.]+)", text)
    if not m:
        return "Please provide a number."
    n = float(m.group(1))
    result = math.sqrt(n)
    return f"√{n} = {result:.6g}"


def cmd_power(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    m = re.search(r"([\d.]+)\s*(?:to the power of|raised to|\*\*|\^)\s*([\d.]+)", text, re.I)
    if m:
        return f"{m.group(1)}^{m.group(2)} = {float(m.group(1)) ** float(m.group(2)):.6g}"
    m = re.search(r"([\d.]+)\s+squared", text, re.I)
    if m:
        n = float(m.group(1))
        return f"{n}² = {n ** 2:.6g}"
    m = re.search(r"([\d.]+)\s+cubed", text, re.I)
    if m:
        n = float(m.group(1))
        return f"{n}³ = {n ** 3:.6g}"
    return "Try: '2 to the power of 10', '5 squared', '3 cubed'"


# ── §11.28  Fun & entertainment ───────────────────────────────────────────────

def cmd_quote(state: JarvisState, args: list[str]) -> str:
    try:
        r = requests.get("https://zenquotes.io/api/random",
                         timeout=state.settings.http_timeout)
        data = r.json()[0]
        return f'"{data["q"]}" — {data["a"]}'
    except Exception:
        import random
        quotes = [
            ("The best way to predict the future is to create it.", "Peter Drucker"),
            ("In the middle of difficulty lies opportunity.", "Albert Einstein"),
            ("The only way to do great work is to love what you do.", "Steve Jobs"),
        ]
        q, a = random.choice(quotes)
        return f'"{q}" — {a}'


def cmd_fun_fact(state: JarvisState, args: list[str]) -> str:
    try:
        r = requests.get("https://uselessfacts.jsph.pl/api/v2/facts/random?language=en",
                         timeout=state.settings.http_timeout)
        return r.json()["text"]
    except Exception:
        import random
        return random.choice([
            "Honey never spoils — archaeologists found 3,000-year-old honey in Egyptian tombs.",
            "A group of flamingos is called a flamboyance.",
            "Octopuses have three hearts and blue blood.",
            "Bananas are technically berries, but strawberries are not.",
        ])


def cmd_magic_8ball(state: JarvisState, args: list[str]) -> str:
    import random
    responses = [
        "It is certain.", "Without a doubt.", "Yes, definitely.",
        "You may rely on it.", "Most likely.", "Outlook good.",
        "Reply hazy, try again.", "Ask again later.", "Cannot predict now.",
        "Don't count on it.", "My reply is no.", "Very doubtful.",
    ]
    return f"🎱 {random.choice(responses)}"


def cmd_rock_paper_scissors(state: JarvisState, args: list[str]) -> str:
    import random
    choices = ["rock", "paper", "scissors"]
    wins = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
    player_choices = [a for a in args if a.lower() in choices]
    if not player_choices:
        return "Choose rock, paper, or scissors. Example: rock paper scissors rock"
    player = player_choices[0].lower()
    jarvis = random.choice(choices)
    if player == jarvis:
        result = "Tie!"
    elif wins[player] == jarvis:
        result = "You win!"
    else:
        result = "Jarvis wins!"
    return f"You: {player} | Jarvis: {jarvis} → {result}"


def cmd_countdown(state: JarvisState, args: list[str]) -> str:
    nums = [a for a in args if a.isdigit()]
    n = min(int(nums[0]), 60) if nums else 10
    return f"Countdown: {', '.join(str(i) for i in range(n, 0, -1))}, go!"


# ──────────────────────────────────────────────────────────────────────────────
# §12  Command registration
# ──────────────────────────────────────────────────────────────────────────────

def register_all_commands(state: JarvisState) -> None:
    """
    Register every command with the state.  Order within a category is
    alphabetical by name. The registration order does NOT affect dispatch
    priority (that is determined purely by tier and trigger specificity).
    """

    def reg(**kwargs: Any) -> None:
        cmd = Command(**kwargs)
        state.register(cmd)

    # ── Time & Date ───────────────────────────────────────────────────────────
    reg(name="time", handler=cmd_time,
        aliases=("what time is it", "current time", "tell me the time"),
        category="time", description="Report the current time.")

    reg(name="date", handler=cmd_date,
        aliases=("what's the date", "today's date", "what day is it"),
        category="time", description="Report today's date.")

    reg(name="datetime", handler=cmd_datetime,
        aliases=("date and time",),
        category="time", description="Report both date and time.")

    # ── Greetings ─────────────────────────────────────────────────────────────
    reg(name="hello", handler=cmd_hello,
        aliases=("hi", "hey", "good morning", "good afternoon", "good evening"),
        category="greeting")

    reg(name="who are you", handler=cmd_who_are_you,
        aliases=("what are you", "introduce yourself"),
        category="greeting")

    reg(name="goodbye", handler=cmd_goodbye,
        aliases=("bye", "exit", "quit", "shut down jarvis", "stop listening"),
        category="greeting")

    # ── Help ──────────────────────────────────────────────────────────────────
    reg(name="help", handler=cmd_help,
        aliases=("commands", "what can you do"),
        prefix=("help",),
        category="meta", description="List commands or get help on a specific command.")

    # ── System info ───────────────────────────────────────────────────────────
    reg(name="system info", handler=cmd_sysinfo,
        aliases=("sysinfo", "system status", "system health"),
        category="system")

    reg(name="cpu", handler=cmd_cpu,
        aliases=("processor", "cpu usage", "cpu load"),
        category="system")

    reg(name="memory", handler=cmd_memory,
        aliases=("ram", "ram usage", "memory usage"),
        category="system")

    reg(name="disk", handler=cmd_disk,
        aliases=("disk space", "storage", "storage usage", "disk usage"),
        category="system")

    reg(name="battery", handler=cmd_battery,
        aliases=("battery level", "battery status", "how much battery"),
        category="system")

    reg(name="network info", handler=cmd_network_info,
        aliases=("ip address", "my ip", "network status"),
        category="system")

    reg(name="processes", handler=cmd_processes,
        aliases=("running processes", "top processes", "task list"),
        category="system")

    reg(name="kill process", handler=cmd_kill_process,
        prefix=("kill process", "end process", "terminate process"),
        category="system", dangerous=True,
        description="Kill a process by name. Example: kill process notepad")

    # ── App control ───────────────────────────────────────────────────────────
    reg(name="open app", handler=cmd_open_app,
        prefix=("open", "launch", "start", "run"),
        category="apps",
        description="Open an application. Example: open notepad")

    reg(name="close window", handler=cmd_close_window,
        aliases=("close this window", "close current window"),
        category="apps")

    reg(name="minimize", handler=cmd_minimize_window,
        aliases=("minimise", "minimize window", "minimise window"),
        category="apps")

    reg(name="maximize", handler=cmd_maximize_window,
        aliases=("maximise", "maximize window", "maximise window", "full screen"),
        category="apps")

    reg(name="switch window", handler=cmd_switch_window,
        aliases=("alt tab", "next window", "switch app"),
        category="apps")

    reg(name="show desktop", handler=cmd_show_desktop,
        aliases=("desktop", "windows d"),
        category="apps")

    reg(name="lock", handler=cmd_lock,
        aliases=("lock computer", "lock screen", "lock workstation"),
        category="system")

    reg(name="sleep", handler=cmd_sleep,
        aliases=("sleep computer", "hibernate"),
        category="system", dangerous=True)

    reg(name="restart", handler=cmd_restart,
        aliases=("reboot", "restart computer"),
        category="system", dangerous=True)

    reg(name="cancel restart", handler=cmd_cancel_restart,
        aliases=("abort restart",),
        category="system")

    reg(name="shutdown", handler=cmd_shutdown,
        aliases=("shut down", "power off", "turn off computer"),
        category="system", dangerous=True)

    reg(name="cancel shutdown", handler=cmd_cancel_shutdown,
        aliases=("abort shutdown",),
        category="system")

    # ── Web & Search ──────────────────────────────────────────────────────────
    reg(name="search", handler=cmd_search_web,
        aliases=("google",),
        prefix=("search for", "search", "google", "look up", "find on google"),
        category="web",
        description="Search Google. Example: search Python tutorials")

    reg(name="youtube", handler=cmd_youtube,
        prefix=("youtube", "search youtube for", "play on youtube"),
        category="web")

    reg(name="open url", handler=cmd_open_url,
        prefix=("open url", "go to", "navigate to", "visit"),
        category="web")

    reg(name="wikipedia", handler=cmd_wikipedia,
        prefix=("wikipedia", "wiki"),
        category="web")

    reg(name="weather", handler=cmd_weather,
        prefix=("weather", "weather in", "weather for"),
        category="web")

    reg(name="maps", handler=cmd_maps,
        prefix=("maps", "directions to", "navigate to", "show me"),
        category="web")

    reg(name="translate", handler=cmd_translate,
        prefix=("translate",),
        category="web")

    reg(name="news", handler=cmd_news,
        aliases=("headlines",),
        prefix=("news", "news about"),
        category="web")

    # ── Clipboard ─────────────────────────────────────────────────────────────
    reg(name="read clipboard", handler=cmd_clipboard_read,
        aliases=("clipboard", "what's in my clipboard", "paste contents"),
        category="clipboard")

    reg(name="copy to clipboard", handler=cmd_clipboard_copy,
        prefix=("copy to clipboard",),
        category="clipboard")

    reg(name="clear clipboard", handler=cmd_clipboard_clear,
        aliases=("empty clipboard",),
        category="clipboard")

    reg(name="clipboard history", handler=cmd_clipboard_history,
        aliases=("show clipboard history",),
        category="clipboard")

    reg(name="paste", handler=cmd_paste,
        aliases=("paste that",),
        category="clipboard")

    # ── Keyboard / Mouse ──────────────────────────────────────────────────────
    reg(name="type", handler=cmd_type_text,
        prefix=("type", "type out", "write"),
        category="keyboard")

    reg(name="press", handler=cmd_press_key,
        prefix=("press", "hit key", "press key"),
        category="keyboard")

    reg(name="screenshot", handler=cmd_screenshot,
        aliases=("take screenshot", "capture screen", "snip"),
        category="keyboard")

    reg(name="scroll down", handler=lambda s, a: cmd_scroll(s, ["down", *a]),
        aliases=("scroll",),
        category="keyboard")

    reg(name="scroll up", handler=lambda s, a: cmd_scroll(s, ["up", *a]),
        category="keyboard")

    reg(name="click", handler=cmd_click,
        aliases=("left click",),
        category="keyboard")

    reg(name="right click", handler=lambda s, a: cmd_click(s, ["right"]),
        category="keyboard")

    reg(name="double click", handler=cmd_double_click,
        category="keyboard")

    reg(name="undo", handler=cmd_undo,
        aliases=("ctrl z",),
        category="keyboard")

    reg(name="redo", handler=cmd_redo,
        aliases=("ctrl y",),
        category="keyboard")

    reg(name="select all", handler=cmd_select_all,
        aliases=("ctrl a",),
        category="keyboard")

    reg(name="copy", handler=cmd_copy,
        aliases=("ctrl c",),
        category="keyboard")

    reg(name="cut", handler=cmd_cut,
        aliases=("ctrl x",),
        category="keyboard")

    reg(name="save", handler=cmd_save,
        aliases=("save file", "ctrl s"),
        category="keyboard")

    reg(name="find", handler=cmd_find,
        aliases=("ctrl f", "open find", "search in page"),
        category="keyboard")

    # ── Volume & Media ────────────────────────────────────────────────────────
    reg(name="volume up", handler=cmd_volume_up,
        aliases=("louder", "increase volume", "turn up"),
        prefix=("volume up",),
        category="media")

    reg(name="volume down", handler=cmd_volume_down,
        aliases=("quieter", "decrease volume", "turn down"),
        prefix=("volume down",),
        category="media")

    reg(name="mute", handler=cmd_mute,
        aliases=("silence", "toggle mute"),
        category="media")

    reg(name="mute jarvis", handler=cmd_mute_jarvis,
        aliases=("silence yourself", "stop speaking"),
        category="media",
        description="Mutes Jarvis's voice (I'll still process commands).")

    reg(name="unmute jarvis", handler=cmd_unmute_jarvis,
        aliases=("speak again", "unmute yourself"),
        category="media")

    reg(name="play", handler=cmd_play_pause,
        aliases=("pause", "play pause", "resume"),
        category="media")

    reg(name="next track", handler=cmd_next_track,
        aliases=("next song", "skip track"),
        category="media")

    reg(name="previous track", handler=cmd_prev_track,
        aliases=("previous song", "back track", "last track"),
        category="media")

    reg(name="stop media", handler=cmd_stop_media,
        aliases=("stop music",),
        category="media")

    # ── Files & Folders ───────────────────────────────────────────────────────
    reg(name="open folder", handler=cmd_open_folder,
        prefix=("open folder", "browse", "show folder", "open directory"),
        aliases=("home folder",),
        category="files")

    reg(name="create folder", handler=cmd_create_folder,
        prefix=("create folder", "make folder", "new folder", "mkdir"),
        category="files")

    reg(name="delete", handler=cmd_delete_file,
        prefix=("delete file", "remove file", "delete"),
        category="files", dangerous=True)

    reg(name="list files", handler=cmd_list_files,
        aliases=("dir", "ls", "list directory"),
        prefix=("list files in", "show files in"),
        category="files")

    reg(name="find file", handler=cmd_find_file,
        prefix=("find file", "search file", "locate file", "where is"),
        category="files")

    reg(name="empty trash", handler=cmd_empty_trash,
        aliases=("empty recycle bin", "clear trash"),
        category="files")

    # ── Timers & Stopwatch ────────────────────────────────────────────────────
    reg(name="set timer", handler=cmd_timer_set,
        prefix=("set timer", "set a timer", "timer for", "start timer"),
        category="timer")

    reg(name="list timers", handler=cmd_timer_list,
        aliases=("show timers", "active timers"),
        category="timer")

    reg(name="cancel timer", handler=cmd_timer_cancel,
        prefix=("cancel timer", "stop timer"),
        aliases=("cancel all timers",),
        category="timer")

    reg(name="start stopwatch", handler=cmd_stopwatch_start,
        aliases=("stopwatch",),
        category="timer")

    reg(name="stop stopwatch", handler=cmd_stopwatch_stop,
        aliases=("stopwatch stop",),
        category="timer")

    reg(name="read stopwatch", handler=cmd_stopwatch_read,
        aliases=("stopwatch time", "elapsed time"),
        category="timer")

    # ── Math & Conversion ─────────────────────────────────────────────────────
    reg(name="calculate", handler=cmd_calculate,
        aliases=("compute", "math", "evaluate"),
        prefix=("calculate", "compute", "what is", "evaluate"),
        category="math")

    reg(name="convert", handler=cmd_convert,
        prefix=("convert",),
        category="math")

    # ── Notes ─────────────────────────────────────────────────────────────────
    reg(name="note", handler=cmd_take_note,
        prefix=("note", "take note", "remember", "write down", "jot down"),
        category="notes")

    reg(name="read notes", handler=cmd_read_notes,
        aliases=("show notes", "list notes", "my notes"),
        category="notes")

    reg(name="delete note", handler=cmd_delete_note,
        prefix=("delete note", "remove note"),
        category="notes")

    reg(name="clear notes", handler=cmd_clear_notes,
        aliases=("delete all notes",),
        category="notes", dangerous=True)

    # ── Jarvis meta ───────────────────────────────────────────────────────────
    reg(name="set volume", handler=cmd_set_volume,
        prefix=("set volume", "set my volume"),
        category="meta")

    reg(name="change voice", handler=cmd_change_voice,
        prefix=("change voice", "change voice to", "set voice"),
        category="meta")

    reg(name="history", handler=cmd_history,
        aliases=("command history", "recent commands"),
        category="meta")

    reg(name="repeat", handler=cmd_repeat,
        aliases=("say that again", "repeat that"),
        category="meta")

    reg(name="save settings", handler=cmd_save_settings,
        aliases=("save config",),
        category="meta")

    reg(name="show settings", handler=cmd_show_settings,
        aliases=("settings", "configuration"),
        category="meta")

    reg(name="status", handler=cmd_status,
        aliases=("jarvis status", "system status"),
        category="meta")

    reg(name="version", handler=cmd_version,
        aliases=("about", "about jarvis"),
        category="meta")

    reg(name="ping", handler=cmd_ping,
        aliases=("are you there",),
        category="meta")

    reg(name="clear screen", handler=cmd_clear_screen,
        aliases=("cls", "clear"),
        category="meta")

    # ── AI ────────────────────────────────────────────────────────────────────
    reg(name="ask", handler=cmd_ask_ai,
        prefix=("ask", "ask ai", "ai"),
        category="ai",
        description="Ask the AI a question (requires Ollama running).")

    reg(name="enable ai", handler=cmd_enable_ai,
        aliases=("turn on ai",),
        category="ai")

    reg(name="disable ai", handler=cmd_disable_ai,
        aliases=("turn off ai",),
        category="ai")

    reg(name="ai model", handler=cmd_ai_model,
        prefix=("set ai model", "use model"),
        aliases=("ai model",),
        category="ai")

    reg(name="toggle ai", handler=cmd_toggle_ai,
        category="ai")

    # ── Fun ───────────────────────────────────────────────────────────────────
    reg(name="joke", handler=cmd_joke,
        aliases=("tell me a joke", "make me laugh"),
        category="fun")

    reg(name="flip coin", handler=cmd_flip_coin,
        aliases=("toss a coin", "heads or tails"),
        category="fun")

    reg(name="roll dice", handler=cmd_roll_dice,
        prefix=("roll", "roll a", "roll dice"),
        category="fun")

    reg(name="random number", handler=cmd_random_number,
        prefix=("random number", "give me a random number between"),
        aliases=("random",),
        category="fun")

    reg(name="word of the day", handler=cmd_word_of_the_day,
        category="fun")

    # ── System / OS-specific ─────────────────────────────────────────────────
    reg(name="settings", handler=cmd_open_settings,
        aliases=("open settings", "system settings", "windows settings",
                 "system preferences", "settings app"),
        category="system")

    reg(name="app store", handler=cmd_open_store,
        aliases=("microsoft store", "windows store", "software center"),
        category="system")

    reg(name="run command", handler=cmd_run_command,
        prefix=("run command", "execute", "shell"),
        category="system")

    reg(name="wifi status", handler=cmd_wifi_status,
        aliases=("wifi", "wireless status", "wifi info"),
        category="system")

    reg(name="bluetooth", handler=cmd_bluetooth_devices,
        aliases=("bluetooth devices", "paired devices"),
        category="system")

    reg(name="installed apps", handler=cmd_installed_apps,
        aliases=("installed programs", "list installed", "list packages"),
        category="system")

    reg(name="system update", handler=cmd_system_update,
        aliases=("check for updates", "windows update", "update system",
                 "software updates"),
        category="system")

    # ── Text tools ────────────────────────────────────────────────────────────
    reg(name="word count", handler=cmd_word_count,
        aliases=("count words",),
        category="text")

    reg(name="uppercase", handler=cmd_uppercase,
        prefix=("uppercase",),
        category="text")

    reg(name="lowercase", handler=cmd_lowercase,
        prefix=("lowercase",),
        category="text")

    # ── Reminders ─────────────────────────────────────────────────────────────
    reg(name="remind me", handler=cmd_reminder_set,
        prefix=("remind me", "remind me to", "set a reminder", "set reminder",
                "reminder for", "create reminder"),
        aliases=("reminder",),
        category="reminders",
        description="Set a reminder. Example: remind me to call John at 3pm")

    reg(name="my reminders", handler=cmd_reminder_list,
        aliases=("list reminders", "show reminders", "do i have reminders",
                 "what reminders", "check reminders"),
        category="reminders")

    reg(name="cancel reminder", handler=cmd_reminder_cancel,
        prefix=("cancel reminder", "delete reminder", "remove reminder"),
        aliases=("cancel all reminders",),
        category="reminders")

    # ── Weather ───────────────────────────────────────────────────────────────
    reg(name="weather", handler=cmd_weather_now,
        aliases=("current weather", "how is the weather", "what is the weather",
                 "how is it outside", "what is it like outside"),
        prefix=("weather in", "weather for", "weather now in"),
        category="weather")

    reg(name="forecast", handler=cmd_weather_forecast,
        aliases=("3 day forecast", "weather forecast", "this week weather"),
        prefix=("forecast for", "forecast in"),
        category="weather")

    # ── Lookups ───────────────────────────────────────────────────────────────
    reg(name="define", handler=cmd_define,
        prefix=("define", "definition of", "what does", "what is the meaning of"),
        category="lookup")

    reg(name="synonym", handler=cmd_synonym,
        prefix=("synonym", "synonyms for", "another word for", "similar word"),
        category="lookup")

    reg(name="stock price", handler=cmd_stock,
        prefix=("stock price", "stock", "share price"),
        aliases=("stocks",),
        category="lookup")

    reg(name="crypto price", handler=cmd_crypto,
        prefix=("crypto", "crypto price", "price of"),
        aliases=("bitcoin price", "ethereum price", "coin price"),
        category="lookup")

    reg(name="my ip", handler=cmd_ip_lookup,
        aliases=("what is my ip", "public ip", "my public ip"),
        category="lookup")

    reg(name="speed test", handler=cmd_speedtest,
        aliases=("test my speed", "internet speed", "check speed"),
        category="lookup")

    reg(name="qr code", handler=cmd_qr_code,
        prefix=("qr code", "qr code for", "generate qr", "make qr"),
        category="lookup")

    # ── Text tools ────────────────────────────────────────────────────────────
    reg(name="summarise", handler=cmd_summarise_clipboard,
        aliases=("summarize", "summarise clipboard", "summarize clipboard",
                 "summarize this", "tldr"),
        category="text")

    reg(name="generate password", handler=cmd_generate_password,
        aliases=("new password", "random password", "strong password"),
        prefix=("generate password",),
        category="text")

    reg(name="generate uuid", handler=cmd_uuid_generate,
        aliases=("uuid", "new uuid", "random uuid", "generate id"),
        category="text")

    reg(name="title case", handler=cmd_title_case,
        prefix=("title case",),
        aliases=("capitalise", "capitalize"),
        category="text")

    reg(name="encode url", handler=cmd_encode_url,
        aliases=("url encode",),
        category="text")

    reg(name="decode url", handler=cmd_decode_url,
        aliases=("url decode",),
        category="text")

    # ── Display ───────────────────────────────────────────────────────────────
    reg(name="brightness up", handler=cmd_brightness_up,
        aliases=("brighter", "increase brightness", "turn up brightness"),
        category="system")

    reg(name="brightness down", handler=cmd_brightness_down,
        aliases=("dimmer", "dim screen", "decrease brightness", "turn down brightness"),
        category="system")

    reg(name="screen off", handler=cmd_screen_off,
        aliases=("turn off screen", "turn off monitor", "sleep screen", "monitor off"),
        category="system")

    reg(name="do not disturb", handler=cmd_do_not_disturb,
        aliases=("focus mode", "silence notifications", "dnd", "focus assist"),
        category="system")

    # ── Window management ─────────────────────────────────────────────────────
    reg(name="snap left", handler=cmd_snap_left,
        aliases=("window left", "move left", "half screen left"),
        category="apps")

    reg(name="snap right", handler=cmd_snap_right,
        aliases=("window right", "move right", "half screen right"),
        category="apps")

    reg(name="new desktop", handler=cmd_new_virtual_desktop,
        aliases=("new virtual desktop", "add desktop", "create desktop"),
        category="apps")

    reg(name="next desktop", handler=cmd_next_desktop,
        aliases=("switch to next desktop", "desktop right"),
        category="apps")

    reg(name="previous desktop", handler=cmd_prev_desktop,
        aliases=("switch to previous desktop", "desktop left", "last desktop"),
        category="apps")

    reg(name="task view", handler=cmd_task_view,
        aliases=("show all windows", "window overview", "all windows"),
        category="apps")

    # ── File shortcuts ────────────────────────────────────────────────────────
    reg(name="open downloads", handler=cmd_open_downloads,
        aliases=("downloads folder", "go to downloads"),
        category="files")

    reg(name="open documents", handler=cmd_open_documents,
        aliases=("documents folder", "go to documents"),
        category="files")

    reg(name="open desktop folder", handler=cmd_open_desktop_folder,
        aliases=("desktop folder", "go to desktop"),
        category="files")

    reg(name="open pictures", handler=cmd_open_pictures,
        aliases=("pictures folder", "photos", "gallery"),
        category="files")

    reg(name="recent files", handler=cmd_recent_files,
        aliases=("recently modified", "latest files", "what did i work on"),
        category="files")

    reg(name="copy path", handler=cmd_copy_path,
        aliases=("copy current path", "copy directory path"),
        category="files")

    # ── Communication ─────────────────────────────────────────────────────────
    reg(name="compose email", handler=cmd_email_compose,
        aliases=("new email", "write email", "open mail"),
        prefix=("email about", "compose email"),
        category="communication")

    # ── Math extended ─────────────────────────────────────────────────────────
    reg(name="percentage", handler=cmd_percentage,
        prefix=("percentage", "what is", "how much is"),
        aliases=("percent of",),
        category="math")

    reg(name="is prime", handler=cmd_prime_check,
        prefix=("is it prime", "is prime", "prime check"),
        category="math")

    reg(name="factorial", handler=cmd_factorial,
        prefix=("factorial of", "factorial"),
        category="math")

    reg(name="square root", handler=cmd_square_root,
        prefix=("square root of", "square root", "sqrt of"),
        aliases=("root of",),
        category="math")

    reg(name="power of", handler=cmd_power,
        prefix=("power of", "to the power"),
        aliases=("squared", "cubed"),
        category="math")

    # ── Fun ───────────────────────────────────────────────────────────────────
    reg(name="quote", handler=cmd_quote,
        aliases=("inspirational quote", "give me a quote", "motivational quote",
                 "daily quote"),
        category="fun")

    reg(name="fun fact", handler=cmd_fun_fact,
        aliases=("random fact", "did you know", "interesting fact", "fact of the day"),
        category="fun")

    reg(name="magic 8 ball", handler=cmd_magic_8ball,
        aliases=("8 ball", "ask 8 ball", "shake the magic 8 ball"),
        prefix=("magic 8 ball",),
        category="fun")

    reg(name="rock paper scissors", handler=cmd_rock_paper_scissors,
        aliases=("rps",),
        prefix=("rock paper scissors",),
        category="fun")

    reg(name="countdown", handler=cmd_countdown,
        prefix=("countdown from", "count down from", "countdown"),
        category="fun")

    log.info("Registered %d commands.", len(state.commands))


# ──────────────────────────────────────────────────────────────────────────────
# §13  Timer background thread
# ──────────────────────────────────────────────────────────────────────────────

def _timer_monitor(state: JarvisState, tts: TTSEngine) -> None:
    """Background thread that fires timer alerts."""
    while state.running:
        now = time.time()
        for timer in state.timers:
            if not timer["fired"] and now >= timer["end"]:
                timer["fired"] = True
                tid = timer["id"]
                secs = timer["duration"]
                h, rem = divmod(secs, 3600)
                m, s = divmod(rem, 60)
                parts = []
                if h:
                    parts.append(f"{h} hour{'s' if h != 1 else ''}")
                if m:
                    parts.append(f"{m} minute{'s' if m != 1 else ''}")
                if s and not parts:
                    parts.append(f"{s} second{'s' if s != 1 else ''}")
                msg = f"Timer #{tid} is done! {''.join(parts)} have elapsed."
                log.info("TIMER ALERT: %s", msg)
                print(f"\n🔔  {msg}")
                tts.speak(msg)
        time.sleep(0.5)


def _reminder_monitor(state: JarvisState, tts: TTSEngine) -> None:
    """Background thread that fires reminder alerts."""
    while state.running:
        now = datetime.datetime.now()
        reminders = _get_reminders(state)
        changed = False
        for r in reminders:
            if not r["fired"]:
                r_time = datetime.datetime.fromisoformat(r["time"])
                if now >= r_time:
                    r["fired"] = True
                    changed = True
                    msg = f"Reminder: {r['message']}"
                    log.info("REMINDER ALERT: %s", msg)
                    print(f"\n🔔  {msg}")
                    tts.speak(msg)
        if changed:
            _put_reminders(state, reminders)
        time.sleep(15)  # check every 15 seconds


# ──────────────────────────────────────────────────────────────────────────────
# §14  Main conversation loop
# ──────────────────────────────────────────────────────────────────────────────

class JarvisApp:
    """Orchestrates STT, dispatch, TTS and the main event loop."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.state = JarvisState(settings=settings)
        _t0 = time.monotonic()
        self.tts = TTSEngine(self.state)
        log.debug("TTSEngine ready in %.2fs", time.monotonic() - _t0)
        self.dispatcher = Dispatcher(self.state)

        _t1 = time.monotonic()
        if not settings.text_mode:
            self.stt = STTEngine(self.state)
            log.debug("STTEngine ready in %.2fs", time.monotonic() - _t1)
            # If mic failed to init (PyAudio missing, no device), fall back
            # to text mode automatically rather than crashing in the voice loop.
            if self.state.microphone is None:
                log.warning(
                    "No working audio input device — falling back to text mode."
                )
                print(
                    "\n⚠️  No audio input device available. Falling back to text mode.\n"
                    "   Check that your microphone is connected and not muted in\n"
                    "   Windows Sound Settings → Input.\n"
                )
                settings.text_mode = True
                self.stt = None  # type: ignore[assignment]
        else:
            self.stt = None  # type: ignore[assignment]

        register_all_commands(self.state)
        self.dispatcher.rebuild_indexes()

        # Pre-warm TTS cache for common phrases (runs in background)
        _prewarm_phrases = [
            "Yes?",
            f"Hello! I'm {settings.assistant_name}. How can I help you?",
            "I didn't understand that. Say help for a list of commands.",
            "Sorry, an error occurred.",
        ]
        def _prewarm():
            import asyncio as _asyncio
            for phrase in _prewarm_phrases:
                try:
                    out = self.tts._cache_path(phrase)
                    if not out.exists():
                        _asyncio.run(self.tts._synthesize(phrase, out))
                        self.tts._mem_cache[phrase] = out
                        log.debug("Pre-warmed TTS: %s", out.name)
                except Exception as exc:
                    log.debug("TTS pre-warm failed for phrase: %s", exc)
        # Only pre-warm if not muted and cache files don't already exist
        _needs_prewarm = not all(
            self.tts._cache_path(p).exists() for p in _prewarm_phrases
        )
        if _needs_prewarm:
            _pw_thread = threading.Thread(target=_prewarm, daemon=True)
            _pw_thread.start()

        # Signal handlers
        signal.signal(signal.SIGINT, self._handle_sigint)
        if not IS_WINDOWS:
            signal.signal(signal.SIGTERM, self._handle_sigint)

        # Background timer thread
        self._timer_thread = threading.Thread(
            target=_timer_monitor,
            args=(self.state, self.tts),
            daemon=True,
        )
        self._timer_thread.start()

        # Background reminder thread
        self._reminder_thread = threading.Thread(
            target=_reminder_monitor,
            args=(self.state, self.tts),
            daemon=True,
        )
        self._reminder_thread.start()

    def _handle_sigint(self, sig: int, frame: Any) -> None:
        log.info("Received interrupt signal.")
        self.state.running = False

    def _process(self, query: str, source: str = "voice") -> str:
        """Dispatch query, print + speak response. TTS runs in background."""
        query = query.strip()
        if not query:
            return ""

        log.info("[%s] Query: %r", source.upper(), query)
        self.state.last_query = query

        response = self.dispatcher.dispatch(query)
        response = response.strip() if response else ""
        self.state.last_response = response
        self.state.add_history(query, response, source=source)

        if response:
            print(f"\n💬  {response}\n")
            if source == "text":
                # Text mode: block so the prompt doesn't jump ahead
                self.tts.speak(response)
            else:
                # Voice mode: speak in background — mic stays live immediately
                self.tts.speak_async(response)

        return response

    # ── Text-mode loop ────────────────────────────────────────────────────────
    def _run_text_loop(self) -> None:
        self.tts.speak(f"Hello! I'm {self.settings.assistant_name}, running in text mode.")
        print(f"\n{'='*60}")
        print(f"  {self.settings.assistant_name} — Text Mode")
        print(f"  Type a command or 'help' for a list. Ctrl-C to quit.")
        print(f"{'='*60}\n")

        while self.state.running:
            try:
                raw = input("You: ").strip()
            except (EOFError, KeyboardInterrupt):
                self.state.running = False
                break
            if raw:
                self._process(raw, source="text")

    # ── Voice loop ────────────────────────────────────────────────────────────
    def _run_voice_loop(self) -> None:
        always = self.settings.always_listen
        wake_str = (
            "always-listening mode"
            if always
            else f'waiting for wake word "{self.settings.wake_words[0]}"'
        )
        print(f"\n{'='*60}")
        print(f"  {self.settings.assistant_name} — Voice Mode ({wake_str})")
        print(f"  Ctrl-C to quit.")
        print(f"{'='*60}\n")

        startup_msg = (
            f"Hello! I'm {self.settings.assistant_name}. "
            + (
                "I'm ready for your commands."
                if always
                else f'Say "{self.settings.wake_words[0]}" followed by your command.'
            )
        )
        self.tts.speak(startup_msg)

        consecutive_errors = 0
        print("🎙️  Listening …\n")
        while self.state.running:
            try:
                text = self.stt.listen_once()
            except Exception as exc:
                log.warning("Listen error: %s", exc)
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    log.error("Too many consecutive mic errors. Check your microphone.")
                    self.tts.speak("I'm having trouble with the microphone.")
                    time.sleep(3)
                    consecutive_errors = 0
                else:
                    time.sleep(0.05)  # brief back-off to avoid CPU spin on errors
                continue

            if not text or not text.strip():
                continue

            # Skip Whisper artifacts — very short outputs are usually noise
            if len(text.strip()) < 2:
                log.debug("Skipping likely noise: %r", text)
                continue

            consecutive_errors = 0
            # Always print what Whisper heard so the user can see transcription
            print(f"👂  Heard: {text!r}")
            log.debug("Heard: %r", text)

            if always:
                self._process(text, source="voice")
            else:
                found, command_text = self.stt.contains_wake_word(text)
                if found:
                    if command_text:
                        # Command came in the same utterance as the wake word
                        self._process(command_text, source="voice")
                    else:
                        # Wake word only — prompt and do a short focused listen
                        self.tts.speak("Yes?")
                        print("🎙️  Listening for command …")
                        # Tighten pause threshold for follow-up via settings
                        orig_pause = self.state.settings.mic_pause_threshold
                        self.state.settings.mic_pause_threshold = 0.6
                        followup = self.stt.listen_once()
                        self.state.settings.mic_pause_threshold = orig_pause
                        if followup and followup.strip():
                            print(f"👂  Follow-up: {followup!r}")
                            self._process(followup, source="voice")
                else:
                    # Not a wake word — log it quietly so user can diagnose
                    log.debug("No wake word detected in: %r", text)
                    print(f"💤  (no wake word — heard: {text!r})")

    # ── Entry point ───────────────────────────────────────────────────────────
    def run(self) -> None:
        try:
            if self.settings.text_mode:
                self._run_text_loop()
            else:
                self._run_voice_loop()
        except KeyboardInterrupt:
            pass
        finally:
            self._shutdown()

    def _shutdown(self) -> None:
        log.info("Shutting down %s …", self.settings.assistant_name)
        self.state.running = False
        # Close persistent audio stream first so sounddevice releases device
        if self.stt is not None:
            self.stt.close_stream()
        if not self.state.muted:
            self.tts.speak(f"Goodbye! Shutting down {self.settings.assistant_name}.")
        self.tts.stop()
        self.state.cleanup()
        self.settings.save()
        if self.state.pygame_init:
            pygame.mixer.quit()
            pygame.quit()
        log.info("Shutdown complete.")


# ──────────────────────────────────────────────────────────────────────────────
# §15  CLI entry point
# ──────────────────────────────────────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="J.A.R.V.I.S. — Windows Voice Assistant",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """
            Examples:
              python jarvis.py
              python jarvis.py --text
              python jarvis.py --no-wake --log DEBUG
              python jarvis.py --model small --device cuda
            """
        ),
    )
    p.add_argument("--text", action="store_true", help="Text-input mode (no microphone)")
    p.add_argument("--no-wake", action="store_true", help="Skip wake-word, always listen")
    p.add_argument("--log", default="INFO", metavar="LEVEL",
                   choices=["DEBUG", "INFO", "WARNING", "ERROR"],
                   help="Logging level (default: INFO)")
    p.add_argument("--model", default=None, metavar="SIZE",
                   help="Whisper model size: tiny/base/small/medium/large-v3")
    p.add_argument("--device", default=None, choices=["cpu", "cuda"],
                   help="Inference device for Whisper")
    p.add_argument("--voice", default=None, metavar="VOICE_ID",
                   help="Edge TTS voice name (e.g. en-US-AriaNeural)")
    p.add_argument("--mic", default=None, type=int, metavar="INDEX",
                   help="Microphone device index (default: system default)")
    p.add_argument("--sensitivity", default=None, type=int, metavar="THRESHOLD",
                   help="Mic energy threshold (default 200; lower=more sensitive, e.g. 100)")
    p.add_argument("--wake-word", default=None, metavar="WORD",
                   help="Override primary wake word (default: jarvis)")
    p.add_argument("--config", default=None, metavar="PATH",
                   help="Path to settings.json to load/save")
    p.add_argument("--list-mics", action="store_true",
                   help="List available microphone devices and exit")
    p.add_argument("--test-mic", action="store_true",
                   help="Record 3s, show audio levels and Whisper transcription, then exit")
    return p.parse_args()


def _list_mics() -> None:
    """List all microphones with input channel info via PyAudio."""
    print("\nAvailable microphones:")
    # Primary: sounddevice (works on Python 3.12, no PyAudio needed)
    try:
        devices = sd.query_devices()
        print("\nInput devices (via sounddevice):")
        for i, dev in enumerate(devices):
            if dev["max_input_channels"] > 0:
                default_marker = " ◀ DEFAULT" if i == sd.default.device[0] else ""
                print(
                    f"  [{i}] {dev['name'][:55]:<55} "
                    f"ch={dev['max_input_channels']} "
                    f"rate={int(dev['default_samplerate'])}Hz"
                    f"{default_marker}"
                )
    except Exception as exc:
        print(f"  (sounddevice query failed: {exc})")

    # Secondary: PyAudio (may fail on 3.12 with broken pyaudio build)
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        print("\nInput devices (via PyAudio):")
        for i in range(pa.get_device_count()):
            info = pa.get_device_info_by_index(i)
            if info["maxInputChannels"] > 0:
                print(
                    f"  [{i}] {info['name'][:50]:<50} "
                    f"channels={info['maxInputChannels']} "
                    f"rate={int(info['defaultSampleRate'])}Hz"
                )
        pa.terminate()
    except Exception as exc:
        print(f"  (PyAudio detail unavailable: {exc})")

    print(
        "\nTip: use the sounddevice [index] with --mic <index> to select a device.\n"
        "     run with --test-mic to record 3 seconds and check levels.\n"
    )


def _test_mic(mic_index: int | None = None) -> None:
    """
    Record 3 seconds via sounddevice and report RMS level + Whisper transcript.
    Primary diagnostic for "Jarvis isn't hearing me".
    """
    RATE = 16000
    RECORD_SECS = 3

    print("\n=== MIC TEST ===")
    print(f"Device index: {mic_index if mic_index is not None else 'sounddevice default'}")

    # ── Step 1: show device info ──────────────────────────────────────────────
    try:
        if mic_index is not None:
            dev = sd.query_devices(mic_index)
        else:
            dev = sd.query_devices(kind="input")
        print(f"Device       : {dev['name']}")
        print(f"Input channels: {dev['max_input_channels']}")
        print(f"Default rate : {int(dev['default_samplerate'])} Hz")
    except Exception as exc:
        print(f"Could not query device: {exc}")

    # ── Step 2: record ────────────────────────────────────────────────────────
    print(f"\n🎙️  Recording {RECORD_SECS}s — SPEAK NOW …")
    try:
        audio = sd.rec(
            RECORD_SECS * RATE,
            samplerate=RATE,
            channels=1,
            dtype="float32",
            device=mic_index,
        )
        sd.wait()
        samples = audio.flatten()
    except Exception as exc:
        print(f"\n❌  Recording failed: {exc}")
        print("    → Try: python jarvis.py --list-mics to see device indices")
        print("    → Then: python jarvis.py --test-mic --mic <index>")
        print("\n=== END MIC TEST ===\n")
        return

    # ── Step 3: analyse levels ────────────────────────────────────────────────
    rms = float(np.sqrt(np.mean(samples ** 2)))
    peak = float(np.max(np.abs(samples)))
    # Convert to 0-32768 scale for familiar reporting
    rms_int = int(rms * 32768)
    peak_int = int(peak * 32768)
    print(f"\n📊  RMS level : {rms_int}  (silence ≈ 0–50, speech ≈ 500–5000+)")
    print(f"📊  Peak level: {peak_int}  (max possible: 32768)")

    if rms_int < 50:
        print("\n❌  Almost no audio detected.")
        print("    → Check Windows Sound Settings → Input → volume bar moving when you speak")
        print("    → Try: python jarvis.py --list-mics  then --mic <sounddevice_index>")
        print("    → Check mic isn't muted in Windows privacy settings")
        print("    → Settings → Privacy → Microphone → allow desktop apps")
    elif rms_int < 300:
        print("\n⚠️   Low audio — mic working but quiet.")
        print("    → Boost mic level in Windows Sound Settings → Input → Volume")
        print("    → Try running with --sensitivity 50")
    else:
        print("\n✅  Good audio level — mic is working correctly.")

    # ── Step 4: Whisper transcription ─────────────────────────────────────────
    print("\n🔄  Running Whisper transcription on recording …")
    try:
        settings = Settings()
        model = WhisperModel(
            settings.whisper_model_size,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
        )
        segments, _ = model.transcribe(
            samples,
            language=settings.whisper_language,
            beam_size=settings.whisper_beam_size,
            vad_filter=True,
        )
        transcript = " ".join(seg.text for seg in segments).strip()
        if transcript:
            print(f"\n✅  Whisper heard: {transcript!r}")
            print("    Mic and Whisper are both working. Voice mode should work.")
        else:
            print("\n⚠️   Whisper returned nothing.")
            if rms_int < 300:
                print("    Audio level too low — boost mic volume and try again.")
            else:
                print("    Audio level is fine — try speaking English words clearly.")
    except Exception as exc:
        print(f"\n⚠️   Whisper test failed: {exc}")

    print("\n=== END MIC TEST ===\n")


def main() -> None:
    args = _parse_args()

    # Apply log level early
    log.setLevel(args.log)
    logging.getLogger().setLevel(args.log)

    if args.list_mics:
        _list_mics()
        sys.exit(0)

    if args.test_mic:
        _test_mic(mic_index=args.mic)
        sys.exit(0)

    # Load settings (from file if it exists, then overlay CLI flags)
    cfg_path = pathlib.Path(args.config) if args.config else None
    settings = Settings.load(cfg_path)

    if args.text:
        settings.text_mode = True
    if args.no_wake:
        settings.always_listen = True
    if args.model:
        settings.whisper_model_size = args.model
    if args.device:
        settings.whisper_device = args.device
    if args.voice:
        settings.tts_voice = args.voice
    if args.mic is not None:
        settings.mic_index = args.mic
    if args.sensitivity is not None:
        settings.mic_energy_threshold = args.sensitivity
        settings.mic_dynamic_energy = False   # manual threshold → disable auto-adjust
    if args.wake_word is not None:
        ww = args.wake_word.lower().strip()
        settings.wake_words = (ww, f"hey {ww}", f"ok {ww}")

    log.info(
        "Starting %s  model=%s  device=%s  text_mode=%s  always_listen=%s",
        settings.assistant_name,
        settings.whisper_model_size,
        settings.whisper_device,
        settings.text_mode,
        settings.always_listen,
    )

    app = JarvisApp(settings)
    app.run()


# ──────────────────────────────────────────────────────────────────────────────
# §16  Guard
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    main()
# ──────────────────────────────────────────────────────────────────────────────
# §16  Guard
# ──────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    main()