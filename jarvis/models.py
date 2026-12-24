"""Core data types: ``Command`` (a registered voice command) and
``JarvisState`` (all mutable runtime state -- never use module globals).
"""
from __future__ import annotations

from .deps import dataclass, field, Any, Callable, threading, queue, pathlib, uuid, datetime, log
from .config import Settings


CommandHandler = Callable[["JarvisState", list[str]], str | None]

ClarificationResume = Callable[["JarvisState", str], str]


class ClarificationNeeded(Exception):
    """
    Raised by a command handler to ask the user a follow-up question
    instead of failing outright (e.g. "remind me" with no parseable time).
    The dispatcher catches this, speaks/shows `question`, and stores
    `resume` to be called with the user's raw next utterance — `resume` is
    responsible for interpreting that text itself (typically via a closure
    that already has whatever was successfully parsed from the original
    phrase, so it never needs to re-parse or reconstruct the original
    command text). If `resume` itself raises ClarificationNeeded again,
    the dispatcher stages that new question the same way, so a handler can
    ask more than one follow-up question if it needs to.
    """
    def __init__(self, question: str, resume: ClarificationResume) -> None:
        self.question = question
        self.resume = resume
        super().__init__(question)


class BrainUnavailable(Exception):
    """
    The AI could not answer and has not done anything yet, so it is safe to
    try the request another way. str(exc) is a sentence fit to be spoken.
    """


@dataclass
class AiCommandResult:
    """What happened when the AI asked for a command to be run."""
    text: str
    ok: bool = True
    needs_confirmation: bool = False   # nothing ran; `text` is the question to ask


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
    # Says what the command would affect, when its arguments alone don't
    # ("note 3"). Used in the "are you sure" question.
    describe: Callable[["JarvisState", list[str]], str] | None = None

    def all_exact_triggers(self) -> list[str]:
        return [self.name, *self.aliases]

    def all_prefix_triggers(self) -> list[str]:
        return list(self.prefix)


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
    # Set by Dispatcher._invoke() when a `dangerous=True` command is about
    # to run: (command, args) awaiting the user's next utterance as a
    # yes/no confirmation. See Dispatcher.dispatch().
    pending_confirmation: tuple[Command, list[str]] | None = None
    # Set by Dispatcher._run() when a handler raises ClarificationNeeded:
    # (resume_callable, question_that_was_asked). See ClarificationNeeded
    # above and Dispatcher.dispatch().
    pending_clarification: tuple["ClarificationResume", str] | None = None
    # The last request ended the conversation: go back to the wake word.
    conversation_over: bool = False
    # Guard the read-modify-write cycles on `timers` / the reminder cache —
    # both are touched by the main thread (command handlers) AND the
    # background monitor threads in timers.py concurrently. Without these,
    # two overlapping updates can silently lose one (e.g. a newly-added
    # reminder disappearing because a concurrent "mark as fired" save
    # overwrote it with a stale snapshot).
    timers_lock: threading.Lock = field(default_factory=threading.Lock)
    reminders_lock: threading.Lock = field(default_factory=threading.Lock)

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

    def drop_temp(self, p: pathlib.Path) -> None:
        """Delete a file from mk_temp() as soon as it is no longer needed."""
        p.unlink(missing_ok=True)
        if p in self._temp_files:
            self._temp_files.remove(p)

    def cleanup(self) -> None:
        for p in self._temp_files:
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        self._temp_files.clear()
        log.info("Temp files cleaned up.")
