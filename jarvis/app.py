"""JarvisApp: orchestrates STT, dispatch, TTS and the main event loop
(both voice mode and text mode).
"""
from __future__ import annotations

from .deps import time, threading, signal, pygame, IS_WINDOWS, Any, log
from .config import Settings
from .models import JarvisState
from .agenda import HeadsUp, scheduled_briefing
from .commands import active_ai, restore_timers
from .tts import TTSEngine
from .speech import SpeechStream
from .brain import create_brain
from .conversation import VoiceLoop
from .storage import take_problems
from .stt import STTEngine
from .wakeword import WakeWordEngine
from .dispatcher import Dispatcher
from .registry import register_all_commands
from .timers import due_reminders, due_timers, watch


MAX_SPOKEN = 600      # characters of a built-in reply that are read out


def _short_enough(response: str) -> str:
    """Nobody wants a list of 150 commands read to them; it is on the screen."""
    if len(response) <= MAX_SPOKEN:
        return response
    cut = max(response.rfind(end, 0, MAX_SPOKEN) for end in ("\n", ". ")) + 1
    return response[:cut or MAX_SPOKEN] + "\nThe rest is on the screen."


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
        self.wake_engine: WakeWordEngine | None = None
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
            elif not settings.always_listen:
                # Only needed when we're actually gating on a wake word —
                # always_listen mode transcribes everything and has no use
                # for wake-word detection.
                self.wake_engine = WakeWordEngine(self.state)
                if self.wake_engine.available:
                    print(f"🎯  Wake-word model active: {self.wake_engine.model_name}")
                else:
                    print("💬  Using text-based wake-word matching (openwakeword "
                          "not installed or disabled — see README to enable it).")
        else:
            self.stt = None  # type: ignore[assignment]

        register_all_commands(self.state)
        self.dispatcher.rebuild_indexes()

        self.brain = self.dispatcher.brain = create_brain(self.state, self.dispatcher)
        ai = active_ai(settings, self.brain is not None)
        if ai == "claude":
            print(f"🧠  Claude is on ({settings.ai_claude_model}).")
        elif ai == "local":
            print(f"🧠  Local AI is on ({settings.ai_model}).")
        else:
            print("🧠  No AI connected: only the built-in phrases will work "
                  "(see \"Connecting Claude\" in the README).")

        # Pre-warm TTS cache for common phrases (runs in background)
        _prewarm_phrases = [
            "Yes?",
            f"Hello! I'm {settings.assistant_name}. How can I help you?",
            "I didn't understand that. Say help for a list of commands.",
            "Sorry, an error occurred.",
        ]
        def _prewarm():
            for phrase in _prewarm_phrases:
                try:
                    # Hold the same lock TTSEngine.speak() uses — without
                    # it, this background thread and a concurrent speak()
                    # call (very likely right at startup: the greeting is
                    # spoken almost immediately) can race on _mem_cache.
                    with self.state.tts_lock:
                        self.tts.prepare(phrase, cache=True)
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

        restore_timers(self.state)
        watch(self.state, self.tts, "timers", lambda: due_timers(self.state), every=0.5)
        watch(self.state, self.tts, "reminders", lambda: due_reminders(self.state), every=5)
        # Damaged files must never go unnoticed
        watch(self.state, self.tts, "stored data", take_problems, every=1)
        watch(self.state, self.tts, "meetings", HeadsUp(self.state), every=20)
        watch(self.state, self.tts, "briefing",
              lambda: scheduled_briefing(self.state), every=20)

    def _handle_sigint(self, sig: int, frame: Any) -> None:
        log.info("Received interrupt signal.")
        self.state.running = False

    def _process(self, query: str, source: str = "voice") -> str:
        """
        Handle one request: print the response, and speak it while it is
        still being written. Voice mode returns without waiting for the
        speech to end, so the microphone can listen for an interruption.
        """
        query = query.strip()
        if not query:
            return ""

        log.info("[%s] Query: %r", source.upper(), query)
        self.state.last_query = query

        speech = SpeechStream(self.tts)
        streamed = False

        def on_text(piece: str) -> None:
            nonlocal streamed
            streamed = True
            speech.feed(piece)

        response = self.dispatcher.dispatch(query, on_text)
        response = response.strip() if response else ""
        if not streamed:
            speech.cache = True     # built-in replies come up again and again
            speech.feed(_short_enough(response))
        speech.finish()
        self.state.last_response = response
        self.state.add_history(query, response, source=source)

        if response:
            print(f"\n💬  {response}\n")
        if source == "text":
            # Text mode: wait, so the prompt doesn't jump ahead
            speech.wait()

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
        use_wake_model = self.wake_engine is not None and self.wake_engine.available
        if always:
            wake_str = "always-listening mode"
        elif use_wake_model:
            wake_str = f'waiting for wake word "{self.settings.wake_words[0]}" (audio-level model)'
        else:
            wake_str = f'waiting for wake word "{self.settings.wake_words[0]}" (transcript matching)'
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

        print("🎙️  Listening …\n")
        VoiceLoop(
            self.state, self.stt, self.tts, self.wake_engine,
            handle=self._process,
            cancel_request=self.brain.cancel if self.brain else lambda: None,
            cancel_pending=self.dispatcher.cancel_pending,
        ).run()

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
