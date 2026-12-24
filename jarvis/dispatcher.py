"""Command dispatch: deterministic exact -> prefix -> fuzzy resolution,
with an AI fallback when nothing matches and AI mode is enabled.
"""
from __future__ import annotations

from .deps import fuzz, rfuzz_process, log
from .models import Command, JarvisState, ClarificationNeeded
from .commands import _APP_MAP, cmd_ask_ai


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

    # Phrases treated as "yes" when confirming a pending dangerous command.
    # Exact match only (after stripping punctuation) — anything else, an
    # unrelated new command, silence, or a misheard phrase, cancels.
    _AFFIRMATIVE = frozenset({
        "yes", "yeah", "yep", "yup", "confirm", "confirmed",
        "do it", "go ahead", "proceed", "affirmative", "sure",
    })

    # ── Main dispatch ──────────────────────────────────────────────────────────
    def dispatch(self, text: str) -> str:
        """
        Dispatch *text* to a command handler.
        Returns the response string (never raises).
        """
        query = text.strip().lower().replace("’", "'").strip(" .!?")

        # ── Pending confirmation for a dangerous command ────────────────────────
        # A dangerous command's first invocation only *stages* it (see
        # _invoke); the very next utterance must be an explicit "yes" or it
        # is cancelled. This intentionally consumes the turn even if it
        # looks like an unrelated command — a fixed, unambiguous
        # confirmation window is safer than trying to guess intent.
        if self.state.pending_confirmation is not None:
            cmd, args = self.state.pending_confirmation
            self.state.pending_confirmation = None
            if query in self._AFFIRMATIVE:
                return self._run(cmd, args)
            return f'Cancelled "{cmd.name}".'

        # ── Pending clarification (a handler asked a follow-up question) ────
        # Same "consumes the very next turn" pattern as confirmation above,
        # but resumes a specific handler's own logic (via the stored
        # `resume` closure) with the raw text, rather than replaying the
        # original command through prefix/fuzzy matching again.
        if self.state.pending_clarification is not None:
            resume, _question = self.state.pending_clarification
            self.state.pending_clarification = None
            try:
                result = resume(self.state, text.strip())
                return result or ""
            except ClarificationNeeded as cn:
                self.state.pending_clarification = (cn.resume, cn.question)
                return cn.question
            except Exception as exc:
                log.exception("Clarification resume raised: %s", exc)
                return f"Sorry, an error occurred: {exc}"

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
        """
        Entry point from dispatch(). Dangerous commands are staged for
        confirmation instead of run immediately; everything else runs now.
        """
        if cmd.dangerous and self.state.settings.confirm_dangerous:
            self.state.pending_confirmation = (cmd, args)
            log.info("Staged dangerous command '%s' pending confirmation.", cmd.name)
            return (
                f'Are you sure you want to "{cmd.name}"? '
                'Say "yes" to confirm, or anything else to cancel.'
            )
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
            return f'Sorry, an error occurred while running "{cmd.name}": {exc}'
