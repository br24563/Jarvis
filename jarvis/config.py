"""Settings: the single source of truth for all runtime configuration."""
from __future__ import annotations

from typing import Any, ClassVar

from .deps import dataclass, field, pathlib, log
from .storage import data_file, load_json, save_json


@dataclass
class Settings:
    # Chosen per run on the command line (or forced when there is no mic).
    # Never saved: one `--text` run used to turn voice mode off for good.
    TRANSIENT: ClassVar[tuple[str, ...]] = ("text_mode", "always_listen")
    CHOICES: ClassVar[dict[str, tuple[str, ...]]] = {
        "ai_provider": ("auto", "claude", "local", "off"),
        "ai_effort": ("low", "medium", "high", "xhigh", "max"),
        "whisper_device": ("cpu", "cuda", "auto"),
    }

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

    # ── Wake word (audio-level) ───────────────────────────────────────────────
    # Uses openWakeWord (free, MIT-licensed, fully local) when installed,
    # for continuous low-cost wake-word detection instead of running full
    # Whisper transcription on every utterance just to check the text for
    # the wake word. Automatically falls back to the old text-matching
    # approach if openwakeword isn't installed — never required.
    wakeword_model_enabled: bool = True
    # openWakeWord ships a small set of pretrained models (hey_jarvis,
    # alexa, hey_mycroft, hey_rhasspy) — there's no generic "any word"
    # mode. Changing `wake_words` above does NOT retrain audio detection;
    # pick the closest bundled model here, or leave the default.
    wakeword_model_name: str = "hey_jarvis"
    wakeword_threshold: float = 0.5           # 0.0-1.0; higher = fewer false triggers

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
    # Max number of cached TTS clips kept on disk; least-recently-used
    # (by file mtime) are evicted once this is exceeded.
    tts_cache_max_files: int = 500

    # ── Behaviour ─────────────────────────────────────────────────────────────
    always_listen: bool = False               # skip wake-word detection
    text_mode: bool = False                   # keyboard-only input
    confirm_dangerous: bool = True            # prompt before destructive ops
    max_history: int = 200                    # command history length

    # ── You ───────────────────────────────────────────────────────────────────
    home_location: str = ""                   # for weather; empty = guess from the internet connection
    briefing_time: str = ""                   # "08:00" = give the daily briefing then; empty = only when asked
    briefing_weekdays_only: bool = False
    meeting_heads_up_minutes: int = 10        # 0 = don't announce meetings

    # ── Networking ────────────────────────────────────────────────────────────
    http_timeout: int = 10                    # seconds

    # ── AI ────────────────────────────────────────────────────────────────────
    # auto   = Claude if this computer is signed in to it, otherwise the local
    #          model below if ai_enabled, otherwise none
    # claude | local | off = exactly that
    # The key itself is never a setting: it comes from ANTHROPIC_API_KEY or
    # `ant auth login`.
    ai_provider: str = "auto"
    ai_claude_model: str = "claude-opus-5-6"  # any Claude 5 model; smaller = cheaper, faster
    ai_effort: str = "low"                    # low = quickest replies; medium | high think longer
    ai_web_search: bool = True                # let Claude look things up online

    # Seconds Jarvis keeps listening after a reply, no wake word needed (0 = off)
    follow_up_seconds: float = 8.0

    # Local model (Ollama or any OpenAI-compatible server): answers only,
    # cannot use commands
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
        """Save to `path`, or to wherever these settings were loaded from."""
        p = path or getattr(self, "_path", None) or data_file("settings.json")
        data = {
            k: str(v) if isinstance(v, pathlib.Path) else list(v) if isinstance(v, tuple) else v
            for k, v in self.__dict__.items()
            if not k.startswith("_") and k not in self.TRANSIENT
        }
        try:
            if p.exists() and load_json(p, {}, "settings") == data:
                return
            save_json(p, data)
            log.info("Settings saved → %s", p)
        except OSError as exc:
            log.error("Could not save settings: %s", exc)

    @classmethod
    def load(cls, path: pathlib.Path | None = None) -> "Settings":
        p = path or data_file("settings.json")
        try:
            raw = load_json(p, {}, "settings")
        except OSError as exc:
            log.warning("Could not read settings (%s); using defaults.", exc)
            raw = {}
        settings = cls()
        for key, value in raw.items():
            if key not in cls.__dataclass_fields__ or key in cls.TRANSIENT:
                continue
            try:
                setattr(settings, key, cls._checked(key, value, getattr(settings, key)))
            except (TypeError, ValueError):
                # One bad value costs that value, not all the others
                log.warning("Setting %s can't be %r; using %r.", key, value,
                            getattr(settings, key))
        settings.__post_init__()
        settings._path = p
        return settings

    @classmethod
    def _checked(cls, key: str, value: Any, default: Any) -> Any:
        """`value` in the type of `default`. Raises if it doesn't fit."""
        if key in cls.CHOICES and value not in cls.CHOICES[key]:
            raise ValueError(key)
        if key == "mic_index":
            return None if value is None else int(value)
        if isinstance(default, pathlib.Path):
            return pathlib.Path(value)
        if isinstance(default, tuple):
            words = tuple(str(w).lower() for w in value) if isinstance(value, list) else ()
            if not words:
                raise ValueError(key)
            return words
        if isinstance(default, bool) or isinstance(value, bool):
            if type(default) is not type(value):
                raise TypeError(key)
            return value
        if isinstance(default, float) and isinstance(value, (int, float)):
            return float(value)
        if type(value) is not type(default):
            raise TypeError(key)
        return value
