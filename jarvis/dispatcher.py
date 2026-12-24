"""Command dispatch.

With Claude available, only requests understood completely run instantly;
everything else goes to it (see _instant). Otherwise: deterministic
exact -> prefix -> fuzzy resolution, then the local model if enabled.

This is also the only door through which the AI can run a command
(run_for_ai), which is where the "ask the user first" rule is enforced.
"""
from __future__ import annotations

from .deps import Any, Callable, fuzz, pathlib, re, rfuzz_process, log
from .models import (
    AiCommandResult, BrainUnavailable, Command, JarvisState, ClarificationNeeded,
)
from .commands import _APP_MAP, active_ai, cmd_ask_ai
from .agenda import names_days
from .memory import SPOKEN_ADD
from .utils import friendly_error, parse_spoken_duration

# Said to end the exchange. Handled here so they are instant and work offline.
SILENCE_PHRASES = frozenset({
    "stop", "stop it", "stop talking", "be quiet", "quiet", "shut up", "enough",
    "never mind", "nevermind", "forget it", "cancel",
})
_THANKS = frozenset({
    "thanks", "thank you", "thanks jarvis", "thank you jarvis", "that's all",
    "that's all thanks", "that's it", "no thanks", "no thank you",
})

# Never offered to the AI: they would let it reconfigure or call itself.
_NOT_FOR_AI = frozenset({"ask", "enable ai", "disable ai", "toggle ai", "ai model"})

# The AI needs a "yes" for these as well as for everything marked dangerous.
# press / paste / click can submit whatever is on screen: a form, a message,
# or a command typed into a terminal, which would sidestep "run command".
_AI_MUST_ASK = frozenset({
    "empty trash", "delete note", "forget", "press", "paste", "click", "double click",
    "right click",
})
_FOLDER_NAMES = frozenset({
    "", "desktop", "documents", "downloads", "pictures", "music", "videos",
    "home", "temp",
})

_KEY = re.compile(
    r"(?:ctrl|control|shift|alt|option|cmd|command|win|enter|return|esc|escape|tab|"
    r"space|backspace|delete|up|down|left|right|home|end|pageup|pagedown|f\d{1,2}|.)"
)
_SUM = re.compile(r"[\d\s.,+\-*/()%^]*\d[\d\s.,+\-*/()%^]*")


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
        # Set by the app when Claude is available; see brain.py
        self.brain: Any = None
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

    # Phrases treated as "yes" when confirming a pending dangerous command.
    # Exact match only (after stripping punctuation) — anything else, an
    # unrelated new command, silence, or a misheard phrase, cancels.
    _AFFIRMATIVE = frozenset({
        "yes", "yeah", "yep", "yup", "confirm", "confirmed",
        "do it", "go ahead", "proceed", "affirmative", "sure",
    })

    # ── Main dispatch ──────────────────────────────────────────────────────────
    def dispatch(self, text: str, on_text: Callable[[str], None] | None = None) -> str:
        """
        Handle one request and return the full response (never raises).

        The AI's words also go to `on_text` as they are written. A command's
        response is only returned.
        """
        self.state.conversation_over = False
        query = text.strip().lower().replace("’", "'").strip(" .!?")

        response = self._answer_pending(query, text)
        if response is None:
            response = self._closing(query)
        if response is None and self._claude_on():
            response = self._instant(query)
            if response is None:
                try:
                    return self.brain.ask(text.strip(), on_text)
                except BrainUnavailable as exc:
                    log.warning("AI unavailable, trying built-in commands: %s", exc)
                    response = self._match(query)
                    if response is None:
                        response = str(exc)
        elif response is None:
            response = self._match(query)
            if response is None:
                if active_ai(self.state.settings, False) == "local":
                    log.info("No command match — routing to local AI: %r", query)
                    response = cmd_ask_ai(self.state, query.split())
                else:
                    response = (f'I didn\'t understand "{text}". '
                                'Say "help" for a list of commands.')

        if self.brain is not None and response:
            # So that "make it fifteen" makes sense to it afterwards
            self.brain.note(text.strip(), response)
        return response

    def _claude_on(self) -> bool:
        available = self.brain is not None and self.brain.available
        return active_ai(self.state.settings, available) == "claude"

    def cancel_pending(self) -> None:
        """Drop an unanswered question, so a much later "yes" means nothing."""
        self.state.pending_confirmation = None
        self.state.pending_clarification = None

    def _answer_pending(self, query: str, text: str) -> str | None:
        """Treat this turn as the answer to a question Jarvis just asked."""
        # A dangerous command's first invocation only *stages* it; the very
        # next utterance must be an explicit "yes" or it is cancelled. This
        # intentionally consumes the turn even if it looks like an unrelated
        # command — a fixed, unambiguous confirmation window is safer than
        # trying to guess intent.
        if self.state.pending_confirmation is not None:
            cmd, args = self.state.pending_confirmation
            self.state.pending_confirmation = None
            if query in self._AFFIRMATIVE:
                return self._run(cmd, args)
            return f'Cancelled "{cmd.name}".'

        # Same pattern, but resumes a specific handler's own logic (via the
        # stored `resume` closure) with the raw text.
        if self.state.pending_clarification is not None:
            resume, _question = self.state.pending_clarification
            self.state.pending_clarification = None
            try:
                return resume(self.state, text.strip()) or ""
            except ClarificationNeeded as cn:
                self.state.pending_clarification = (cn.resume, cn.question)
                return cn.question
            except Exception as exc:
                log.exception("Clarification resume raised: %s", exc)
                return f"Sorry, that didn't work: {friendly_error(exc)}."
        return None

    def _closing(self, query: str) -> str | None:
        if query in SILENCE_PHRASES:
            self.state.conversation_over = True
            return ""
        if query in _THANKS:
            self.state.conversation_over = True
            return "You're welcome."
        return None

    def _instant(self, query: str) -> str | None:
        """
        Run `query` without the AI, but only if all of it is understood.

        "Starts with a trigger" is not enough: "what is" is a calculator
        trigger, "remember" a note trigger and "open" an app trigger, so
        "what is the capital of France" or "open Spotify and play some jazz"
        would be answered wrongly or half done.
        """
        cmd = self._exact.get(query)
        if cmd is not None:
            return None if cmd.name == "ask" else self._invoke(cmd, query, args=[])
        for pfx, cmd in self._prefix_list:
            if not query.startswith(pfx + " "):
                continue
            rest = query[len(pfx):].strip()
            understood = (
                (cmd.name == "set timer" and parse_spoken_duration(rest)[1])
                or (cmd.name == "open app" and rest in _APP_MAP)
                or (cmd.name == "calculate" and _SUM.fullmatch(rest) is not None)
                or (cmd.name == "add to list" and SPOKEN_ADD.fullmatch(rest) is not None)
                or (cmd.name == "read list" and rest.endswith(" list")
                    and len(rest.split()) <= 4)
                or (cmd.name == "calendar" and names_days(rest))
                or (cmd.name == "type" and pfx in ("type", "type out"))
                or (cmd.name == "press"
                    and all(_KEY.fullmatch(k) for k in re.split(r"[\s+]+", rest)))
            )
            return self._invoke(cmd, query, args=rest.split()) if understood else None
        return None

    def _match(self, query: str) -> str | None:
        """Built-in matching without the AI. None if nothing fits."""
        # ── Tier 1: exact O(1) ────────────────────────────────────────────────
        if query in self._exact:
            return self._invoke(self._exact[query], query, args=[])

        # ── Tier 2: prefix O(P) ───────────────────────────────────────────────
        for pfx, cmd in self._prefix_list:
            if query.startswith(pfx + " ") or query == pfx:
                if pfx in ("what is", "how much is") and not re.search(r"\d", query):
                    continue        # a question, not a sum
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
                        return self._match(best_text)
        return None

    # ── The AI's way in ───────────────────────────────────────────────────────
    def ai_commands(self) -> dict[str, Command]:
        """Commands the AI may ask for."""
        return {n: c for n, c in self.state.commands.items() if n not in _NOT_FOR_AI}

    def run_for_ai(self, name: str, arguments: str) -> AiCommandResult:
        """
        Run a command the AI picked, or stage it and return the question to
        ask. Unlike a command the user spoke, this ignores
        `confirm_dangerous=False`: the user did not choose these words.
        """
        cmd = self.ai_commands().get(name)
        if cmd is None:
            return AiCommandResult(f'There is no command called "{name}".', ok=False)
        args = arguments.split()

        if self._ai_must_ask(cmd, args):
            if self.state.pending_confirmation is not None:
                return AiCommandResult(
                    "Not done: another action is already waiting for the user's yes. "
                    "Only one can wait at a time.", ok=False)
            self.state.pending_confirmation = (cmd, args)
            log.info("AI staged '%s' pending confirmation.", cmd.name)
            return AiCommandResult(self._question(cmd, args), needs_confirmation=True)

        try:
            return AiCommandResult(cmd.handler(self.state, args) or "Done.")
        except ClarificationNeeded as cn:
            # The model can ask this in its own words, or already knows
            return AiCommandResult(f"Not done, more detail needed: {cn.question}", ok=False)
        except Exception as exc:
            log.exception("Command '%s' raised: %s", cmd.name, exc)
            return AiCommandResult(f'"{cmd.name}" failed: {friendly_error(exc)}', ok=False)

    @staticmethod
    def _ai_must_ask(cmd: Command, args: list[str]) -> bool:
        if cmd.dangerous or cmd.name in _AI_MUST_ASK:
            return True
        target = " ".join(args)
        if cmd.name == "open app":
            # An unknown name is run as a program, arguments and all
            return target.lower() not in _APP_MAP
        if cmd.name == "open folder":
            # Opening a file can run it
            return target.lower() not in _FOLDER_NAMES and not pathlib.Path(target).is_dir()
        return False

    def _question(self, cmd: Command, args: list[str]) -> str:
        what = " ".join([cmd.name, *args])
        if cmd.describe is not None:
            what = cmd.describe(self.state, args)
        return (f'Are you sure you want to "{what}"? '
                'Say "yes" to confirm, or anything else to cancel.')

    def _invoke(self, cmd: Command, original: str, args: list[str]) -> str:
        """
        Entry point from dispatch(). Dangerous commands are staged for
        confirmation instead of run immediately; everything else runs now.
        """
        if cmd.dangerous and self.state.settings.confirm_dangerous:
            self.state.pending_confirmation = (cmd, args)
            log.info("Staged dangerous command '%s' pending confirmation.", cmd.name)
            return self._question(cmd, args)
        return self._run(cmd, args)

    def _run(self, cmd: Command, args: list[str]) -> str:
        """Actually call the handler. Never raises."""
        try:
            result = cmd.handler(self.state, args)
            return result or ""
        except ClarificationNeeded as cn:
            self.state.pending_clarification = (cn.resume, cn.question)
            log.info("Command '%s' needs clarification: %s", cmd.name, cn.question)
            return cn.question
        except Exception as exc:
            log.exception("Command '%s' raised: %s", cmd.name, exc)
            return f'Sorry, "{cmd.name}" didn\'t work: {friendly_error(exc)}.'
