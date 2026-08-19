"""JarvisApp: orchestrates STT, dispatch, TTS and the main event loop
(both voice mode and text mode).
"""
from __future__ import annotations

from .deps import time, threading, signal, pygame, IS_WINDOWS, Any, log
from .config import Settings
from .models import JarvisState
from .tts import TTSEngine
from .stt import STTEngine
from .wakeword import WakeWordEngine
from .dispatcher import Dispatcher
from .registry import register_all_commands
from .timers import _timer_monitor, _reminder_monitor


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
                    # Hold the same lock TTSEngine.speak() uses — without
                    # it, this background thread and a concurrent speak()
                    # call (very likely right at startup: the greeting is
                    # spoken almost immediately) can race on _mem_cache
                    # and on writing the same cache file.
                    with self.state.tts_lock:
                        if out.exists():
                            continue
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
        use_wake_model = (not always) and self.wake_engine is not None and self.wake_engine.available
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
        if always:
            self._run_voice_loop_always_listen()
        elif use_wake_model:
            self._run_voice_loop_wake_model()
        else:
            self._run_voice_loop_transcript_matching()

    def _run_voice_loop_always_listen(self) -> None:
        """No wake-word gating at all — transcribe and process everything."""
        consecutive_errors = 0
        while self.state.running:
            try:
                text = self.stt.listen_once()
            except Exception as exc:
                consecutive_errors = self._handle_listen_error(exc, consecutive_errors)
                continue
            if not text or len(text.strip()) < 2:
                continue
            consecutive_errors = 0
            print(f"👂  Heard: {text!r}")
            self._process(text, source="voice")

    def _run_voice_loop_wake_model(self) -> None:
        """
        Cheap continuous audio-level wake-word detection (openWakeWord).
        Whisper only runs for the follow-up command after a trigger, never
        just to check whether the wake word was said.
        """
        while self.state.running:
            detected = self.stt.listen_for_wake_word(self.wake_engine)

            if not self.wake_engine.available:
                # The engine disabled itself mid-session (an unexpected
                # inference error — see WakeWordEngine.process_chunk).
                # Without this check, listen_for_wake_word() would just
                # keep returning False forever and Jarvis would silently
                # stop responding to the wake word for the rest of the
                # run, with no visible sign anything was wrong.
                log.warning(
                    "Wake-word model stopped working mid-session — "
                    "switching to text-transcript wake-word matching "
                    "for the rest of this run."
                )
                print(
                    "\n⚠️  Wake-word model stopped working — switching to "
                    "text-based wake-word matching.\n"
                )
                self._run_voice_loop_transcript_matching()
                return

            if not detected:
                continue  # state.running went False, or a transient device error

            self.wake_engine.reset()
            print("🎯  Wake word detected!")
            self.tts.speak("Yes?")
            print("🎙️  Listening for command …")
            orig_pause = self.state.settings.mic_pause_threshold
            self.state.settings.mic_pause_threshold = 0.6
            try:
                command_text = self.stt.listen_once()
            except Exception as exc:
                log.warning("Listen error after wake word: %s", exc)
                command_text = None
            finally:
                self.state.settings.mic_pause_threshold = orig_pause
            if command_text and command_text.strip():
                print(f"👂  Heard: {command_text!r}")
                self._process(command_text, source="voice")

    def _run_voice_loop_transcript_matching(self) -> None:
        """
        Fallback used when openwakeword isn't installed/enabled: transcribe
        every utterance with Whisper, then check the text for the wake
        word — the original behavior, preserved so this feature is a pure
        opt-in upgrade rather than a hard requirement.
        """
        consecutive_errors = 0
        while self.state.running:
            try:
                text = self.stt.listen_once()
            except Exception as exc:
                consecutive_errors = self._handle_listen_error(exc, consecutive_errors)
                continue

            if not text or len(text.strip()) < 2:
                continue

            consecutive_errors = 0
            print(f"👂  Heard: {text!r}")
            log.debug("Heard: %r", text)

            found, command_text = self.stt.contains_wake_word(text)
            if found:
                if command_text:
                    # Command came in the same utterance as the wake word
                    self._process(command_text, source="voice")
                else:
                    # Wake word only — prompt and do a short focused listen
                    self.tts.speak("Yes?")
                    print("🎙️  Listening for command …")
                    orig_pause = self.state.settings.mic_pause_threshold
                    self.state.settings.mic_pause_threshold = 0.6
                    followup = self.stt.listen_once()
                    self.state.settings.mic_pause_threshold = orig_pause
                    if followup and followup.strip():
                        print(f"👂  Follow-up: {followup!r}")
                        self._process(followup, source="voice")
            else:
                log.debug("No wake word detected in: %r", text)
                print(f"💤  (no wake word — heard: {text!r})")

    def _handle_listen_error(self, exc: Exception, consecutive_errors: int) -> int:
        log.warning("Listen error: %s", exc)
        consecutive_errors += 1
        if consecutive_errors >= 5:
            log.error("Too many consecutive mic errors. Check your microphone.")
            self.tts.speak("I'm having trouble with the microphone.")
            time.sleep(3)
            return 0
        time.sleep(0.05)  # brief back-off to avoid CPU spin on errors
        return consecutive_errors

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
