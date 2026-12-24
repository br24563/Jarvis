"""The spoken conversation: whose turn it is, and what happens when the user
cuts in.

The main thread owns the microphone and never does anything slow. Each request
is handled on its own thread, so that Jarvis can still hear "stop" while it is
thinking or talking.

    waiting for the wake word
        -> request -> thinking / talking -> follow-up window -> request ...
                          |                        |
                    "stop" or wake word      nobody speaks
"""
from __future__ import annotations

from .deps import Any, Callable, log, threading, time
from .models import JarvisState
from .stt import STTEngine

ANSWER_WINDOW = 15.0      # seconds to answer a question Jarvis asked
COMMAND_WINDOW = 8.0      # seconds to start speaking after the wake word
MIC_RETRY = 5.0           # seconds between looks for a missing microphone
SAME_BREATH = 1.0         # "Jarvis, <command>" without waiting for a "Yes?"


class VoiceLoop:
    def __init__(
        self,
        state: JarvisState,
        stt: Any,
        tts: Any,
        wake_engine: Any,
        handle: Callable[[str], None],
        cancel_request: Callable[[], None],
        cancel_pending: Callable[[], None],
    ) -> None:
        self.state = state
        self.stt = stt
        self.tts = tts
        # Sound-based wake word, or None to look for it in transcripts
        self.wake_engine = wake_engine if wake_engine and wake_engine.available else None
        self.handle = handle
        self.cancel_request = cancel_request
        self.cancel_pending = cancel_pending
        self._worker: threading.Thread | None = None
        self._window: float | None = None    # listen without wake word, this long
        self._errors = 0

    # ── Main loop ─────────────────────────────────────────────────────────────
    def run(self) -> None:
        # Now, not on first use: that would be while the first command is spoken
        self.stt.calibrate()
        while self.state.running:
            try:
                if self._busy():
                    self._while_busy()
                    continue
                if self._worker is not None:
                    self._worker = None
                    self._reply_finished()
                text = self._next_request()
                self._microphone_works()
            except Exception as exc:
                self._device_error(exc)
                continue
            if text and len(text.strip()) >= 2:
                self._start(text.strip())
        if self._worker is not None:
            self._worker.join(10)       # let a goodbye be said

    def _start(self, text: str) -> None:
        print(f"👂  Heard: {text!r}")
        self._window = None
        self._worker = threading.Thread(target=self.handle, args=(text,), daemon=True)
        self._worker.start()

    def _busy(self) -> bool:
        thinking = self._worker is not None and self._worker.is_alive()
        return thinking or self.tts.busy

    def _give_up_listening(self) -> bool:
        """Something else needs the loop: an alert is playing, or we're quitting."""
        return self.tts.busy or not self.state.running

    # ── Thinking or talking ───────────────────────────────────────────────────
    def _while_busy(self) -> None:
        kind = self.stt.listen_for_interrupt(
            self._busy, lambda: self.tts.now_saying, self.wake_engine)
        if kind is None:
            return
        self.cancel_request()
        self.tts.interrupt()
        # An unanswered "are you sure" must not survive being talked over
        self.cancel_pending()
        self._worker = None             # it may linger, but can no longer act
        if kind == "wake":
            if self.wake_engine is not None:
                self.wake_engine.reset()
            self._window = COMMAND_WINDOW
            print("🎙️  Listening …")
        else:
            self._window = None
            print("🤫  Stopped.")

    def _reply_finished(self) -> None:
        self.stt.settle()
        if self._waiting_for_answer():
            self._window = ANSWER_WINDOW
        elif self.state.conversation_over or self.state.settings.follow_up_seconds <= 0:
            self._window = None
        else:
            self._window = self.state.settings.follow_up_seconds

    def _waiting_for_answer(self) -> bool:
        return (self.state.pending_confirmation is not None
                or self.state.pending_clarification is not None)

    # ── Listening ─────────────────────────────────────────────────────────────
    def _next_request(self) -> str | None:
        if self.state.settings.always_listen:
            return self.stt.listen_once(abort=self._give_up_listening)
        if self._window is not None:
            text = self.stt.listen_once(self._window, self._give_up_listening)
            if not text and not self._give_up_listening():
                self._window = None
                self.cancel_pending()
                print("💤  Waiting for the wake word.")
            return text
        if self.wake_engine is not None:
            return self._wait_for_wake_sound()
        return self._wait_for_wake_text()

    def _wait_for_wake_sound(self) -> str | None:
        detected = self.stt.listen_for_wake_word(self.wake_engine, self._give_up_listening)
        if not self.wake_engine.available:
            # It disables itself on an unexpected error. Without this check
            # Jarvis would simply never react to its name again.
            log.warning("Wake-word model stopped working mid-session — switching "
                        "to text-based matching for the rest of this run.")
            print("\n⚠️  Wake-word model stopped working — switching to "
                  "text-based wake-word matching.\n")
            self.wake_engine = None
            return None
        if not detected:
            return None
        self.wake_engine.reset()
        print("🎯  Wake word detected!")
        # Most people say it all in one breath
        text = self._without_wake_word(
            self.stt.listen_once(SAME_BREATH, self._give_up_listening))
        return text or self._prompt()

    def _wait_for_wake_text(self) -> str | None:
        text = self.stt.listen_once(abort=self._give_up_listening)
        if not text or len(text.strip()) < 2:
            return None
        found, command = self.stt.contains_wake_word(text)
        if not found:
            print(f"💤  (no wake word — heard: {text!r})")
            return None
        return command or self._prompt()

    def _prompt(self) -> str | None:
        self.tts.speak("Yes?")
        print("🎙️  Listening for command …")
        return self.stt.listen_once(COMMAND_WINDOW, self._give_up_listening)

    def _without_wake_word(self, text: str | None) -> str | None:
        """The recording may start with the tail of the wake word itself."""
        if not text:
            return None
        plain = text.lower().strip(" ,.!?-")
        for word in sorted(self.state.settings.wake_words, key=len, reverse=True):
            if plain.startswith(word):
                return text.strip(" ,.!?-")[len(word):].strip(" ,.!?-") or None
        return None if plain in STTEngine._WAKE_MISHEARS else text

    # ── Trouble with the microphone ───────────────────────────────────────────
    def _device_error(self, exc: Exception) -> None:
        self._errors += 1
        if self._errors < 5:
            log.warning("Listen error: %s", exc)
            time.sleep(0.05)
            return
        if self._errors == 5:
            # Once. It may stay unplugged for hours
            log.error("Microphone lost: %s", exc)
            print("\n⚠️  I can't hear anything: the microphone isn't working.\n")
            self.tts.speak("I've lost the microphone. I'll keep looking for it.")
        time.sleep(MIC_RETRY)
        self.stt.reconnect()

    def _microphone_works(self) -> None:
        if self._errors >= 5:
            log.info("Microphone is back.")
            self.tts.speak("I can hear you again.")
        self._errors = 0
