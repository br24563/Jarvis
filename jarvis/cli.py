"""Command-line entry point: argument parsing, microphone diagnostics
(``--list-mics`` / ``--test-mic``), and ``main()``.
"""
from __future__ import annotations

from .deps import (
    argparse, textwrap, sys, pathlib, time, logging, log,
    sd, np, WhisperModel, edge_tts, pygame, requests, asyncio,
)
from .config import Settings
from .app import JarvisApp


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
    p.add_argument("--no-wakeword-model", action="store_true",
                   help="Disable the openwakeword audio-level detector even if "
                        "installed, forcing text-transcript wake-word matching")
    p.add_argument("--wakeword-model", default=None, metavar="NAME",
                   help="openwakeword model name (default: hey_jarvis)")
    p.add_argument("--wakeword-threshold", default=None, type=float, metavar="FLOAT",
                   help="Wake-word detection confidence threshold, 0.0-1.0 (default 0.5)")
    p.add_argument("--ai", default=None, choices=["auto", "claude", "local", "off"],
                   help="Which AI understands what the built-in phrases don't "
                        "(default auto: Claude if signed in, else the local model if enabled)")
    p.add_argument("--autostart", default=None, choices=["on", "off"],
                   help="Start Jarvis when you sign in to your computer, then exit")
    p.add_argument("--add-calendar", action="store_true",
                   help="Connect a calendar by its private iCal address, then exit")
    p.add_argument("--remove-calendars", action="store_true",
                   help="Forget all connected calendars, then exit")
    p.add_argument("--config", default=None, metavar="PATH",
                   help="Path to settings.json to load/save")
    p.add_argument("--list-mics", action="store_true",
                   help="List available microphone devices and exit")
    p.add_argument("--test-mic", action="store_true",
                   help="Record 3s, show audio levels and Whisper transcription, then exit")
    p.add_argument("--selftest", action="store_true",
                   help="Check every subsystem (settings, commands, mic, Whisper, TTS, "
                        "audio playback, wake-word model, AI endpoint) and exit. "
                        "Exit code 0 if all critical checks pass.")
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


def _print_selftest_report(results: list[tuple[str, str, str]]) -> None:
    icon = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭️ "}
    print("\n=== J.A.R.V.I.S. SELF-TEST ===\n")
    for status, name, detail in results:
        print(f"{icon.get(status, '?')} [{status:4}] {name}: {detail}")
    n_pass = sum(1 for s, _, _ in results if s == "PASS")
    n_fail = sum(1 for s, _, _ in results if s == "FAIL")
    n_skip = sum(1 for s, _, _ in results if s == "SKIP")
    print(f"\n{n_pass} passed, {n_fail} failed, {n_skip} skipped.\n")
    if n_fail:
        print("Some checks failed — see details above. Jarvis may not work "
              "correctly until these are resolved.\n")
    else:
        print("All critical checks passed. Jarvis should be ready to run.\n")


def _selftest(config_path: pathlib.Path | None = None) -> int:
    """
    Run a quick diagnostic pass over every subsystem and report pass/fail
    with the specific reason for each.

    Checks that are optional by design — microphone, the openwakeword
    model, either AI — never affect the exit code even on failure:
    Jarvis is fully functional without any of them (text mode, transcript
    wake-word matching, and AI disabled, respectively). Returns 0 if every
    CRITICAL check passes, 1 otherwise — safe to use in a script or CI.
    """
    results: list[tuple[str, str, str]] = []
    critical_failed = False

    # 1. Settings
    try:
        settings = Settings.load(config_path)
        results.append(("PASS", "Settings", f"assistant_name={settings.assistant_name!r}"))
    except Exception as exc:
        results.append(("FAIL", "Settings", str(exc)))
        _print_selftest_report(results)
        return 1  # nothing else can run without settings

    # 2. Command registry / dispatch pipeline
    try:
        from .models import JarvisState
        from .registry import register_all_commands
        state = JarvisState(settings=settings)
        register_all_commands(state)
        n = len(state.commands)
        if n < 50:
            results.append(("FAIL", "Command registry",
                            f"only {n} commands registered (expected 100+)"))
            critical_failed = True
        else:
            results.append(("PASS", "Command registry", f"{n} commands registered"))
    except Exception as exc:
        results.append(("FAIL", "Command registry", str(exc)))
        critical_failed = True

    # 3. Microphone (informational — text mode works without one)
    try:
        devices = sd.query_devices()
        input_devices = [d for d in devices if d["max_input_channels"] > 0]
        if input_devices:
            results.append(("PASS", "Microphone",
                            f"{len(input_devices)} input device(s) found"))
        else:
            results.append(("SKIP", "Microphone",
                            "no input devices found — text mode (--text) will still work"))
    except Exception as exc:
        results.append(("SKIP", "Microphone", f"could not query audio devices: {exc}"))

    # 4. Whisper model load
    try:
        t0 = time.monotonic()
        WhisperModel(
            settings.whisper_model_size,
            device=settings.whisper_device,
            compute_type=settings.whisper_compute_type,
        )
        elapsed = time.monotonic() - t0
        results.append(("PASS", "Whisper model",
                        f"'{settings.whisper_model_size}' loaded in {elapsed:.1f}s"))
    except Exception as exc:
        results.append(("FAIL", "Whisper model", f"{exc} (needs internet on first run "
                        "to download the model)"))
        critical_failed = True

    # 5. TTS synthesis (edge-tts — needs internet)
    try:
        async def _try_tts() -> int:
            out_path = settings.cache_dir / "_selftest_tts.mp3"
            communicate = edge_tts.Communicate("test", settings.tts_voice)
            await communicate.save(str(out_path))
            size = out_path.stat().st_size
            out_path.unlink(missing_ok=True)
            return size

        size = asyncio.run(_try_tts())
        if size > 0:
            results.append(("PASS", "TTS (edge-tts)", f"synthesized {size} bytes"))
        else:
            results.append(("FAIL", "TTS (edge-tts)", "synthesis produced an empty file"))
            critical_failed = True
    except Exception as exc:
        results.append(("FAIL", "TTS (edge-tts)", f"{exc} (needs internet access)"))
        critical_failed = True

    # 6. Audio playback (pygame mixer)
    try:
        pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
        pygame.mixer.quit()
        results.append(("PASS", "Audio playback (pygame)", "mixer initialized OK"))
    except Exception as exc:
        results.append(("FAIL", "Audio playback (pygame)", str(exc)))
        critical_failed = True

    # 7. Wake-word model (informational — falls back to transcript matching)
    try:
        from .wakeword import WakeWordEngine
        wake_engine = WakeWordEngine(state)
        if wake_engine.available:
            results.append(("PASS", "Wake-word model", f"'{wake_engine.model_name}' loaded"))
        else:
            results.append(("SKIP", "Wake-word model",
                            "not installed/enabled — falls back to text-transcript "
                            "wake-word matching (pip install -r requirements-wakeword.txt)"))
    except Exception as exc:
        results.append(("SKIP", "Wake-word model", str(exc)))

    # 8. Claude (informational). Looking up the model checks the sign-in, the
    # connection and the model name, and costs nothing.
    try:
        from .brain import _explain, create_brain
        from .dispatcher import Dispatcher
        brain = None
        if settings.ai_provider in ("auto", "claude"):
            brain = create_brain(state, Dispatcher(state))
        if settings.ai_provider not in ("auto", "claude"):
            results.append(("SKIP", "Claude", f"ai_provider is '{settings.ai_provider}'"))
        elif brain is None:
            results.append(("SKIP", "Claude", "not signed in — only the built-in phrases "
                            "will work (see 'Connecting Claude' in the README)"))
        else:
            try:
                brain.client.models.retrieve(settings.ai_claude_model)
                results.append(("PASS", "Claude", f"signed in, {settings.ai_claude_model} available"))
            except Exception as exc:
                results.append(("FAIL", "Claude", f"{_explain(exc)} ({type(exc).__name__}; "
                                "non-critical: built-in phrases still work)"))
    except Exception as exc:
        results.append(("SKIP", "Claude", f"could not check: {exc}"))

    # 9. Local AI endpoint (informational — only checked if enabled)
    if settings.ai_provider == "local" or settings.ai_enabled:
        try:
            base = settings.ai_base_url.split("/api/", 1)[0]
            requests.get(base, timeout=3)
            results.append(("PASS", "Local AI", f"reachable at {base}"))
        except Exception as exc:
            results.append(("FAIL", "Local AI",
                            f"{exc} — the local model won't answer until this is reachable "
                            "(non-critical: AI is optional)"))
    else:
        results.append(("SKIP", "Local AI", "not enabled"))

    _print_selftest_report(results)
    return 1 if critical_failed else 0


def _add_calendar() -> int:
    """Asks for the address instead of taking it as an argument: it is a secret,
    and the shell keeps a history."""
    import getpass

    from .agenda import CalendarError, add_calendar
    print("\nPaste your calendar's private iCal address and press Enter. It won't be shown.\n"
          "  Google : Settings > your calendar > Integrate calendar > Secret address in iCal format\n"
          "  Outlook: Settings > Calendar > Shared calendars > Publish a calendar > ICS\n"
          "  Apple  : Calendar > the share icon next to a calendar > Public Calendar\n"
          "The path of an .ics file works too.\n")
    try:
        source = getpass.getpass("Address: ")
    except (EOFError, KeyboardInterrupt):
        return 1
    if not source.strip():
        print("Nothing entered.")
        return 1
    try:
        n = add_calendar(source)
    except CalendarError as exc:
        print(f"❌  {exc}")
        return 1
    print(f"✅  Connected: {n} event{'s' if n != 1 else ''} in the next 30 days.")
    return 0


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

    if args.selftest:
        sys.exit(_selftest(pathlib.Path(args.config) if args.config else None))

    if args.autostart:
        from .startup import set_autostart
        print(set_autostart(args.autostart == "on"))
        sys.exit(0)
    if args.add_calendar:
        sys.exit(_add_calendar())
    if args.remove_calendars:
        from .agenda import remove_calendars
        print(f"Forgot {remove_calendars()} calendar(s).")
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
    if args.ai:
        settings.ai_provider = args.ai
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
        if args.wakeword_model is None:
            from .wakeword import BUNDLED_MODEL_ALIASES
            if ww not in BUNDLED_MODEL_ALIASES:
                # openWakeWord's bundled models are wake-phrase-specific —
                # a custom wake word with no matching model would otherwise
                # leave the audio-level detector silently listening for
                # "hey_jarvis" while text-matching looks for the new word.
                # Fall back cleanly instead of leaving that mismatch.
                settings.wakeword_model_enabled = False
                log.info(
                    "Custom wake word '%s' has no matching openwakeword model "
                    "— using text-transcript wake-word matching instead. "
                    "(Pass --wakeword-model to use a bundled model explicitly.)",
                    ww,
                )
    if args.no_wakeword_model:
        settings.wakeword_model_enabled = False
    if args.wakeword_model is not None:
        settings.wakeword_model_name = args.wakeword_model
    if args.wakeword_threshold is not None:
        settings.wakeword_threshold = args.wakeword_threshold

    log.info(
        "Starting %s  model=%s  device=%s  text_mode=%s  always_listen=%s",
        settings.assistant_name,
        settings.whisper_model_size,
        settings.whisper_device,
        settings.text_mode,
        settings.always_listen,
    )

    from .deps import _LOG_DIR
    from .startup import claim_single_instance, remove_old_logs
    remove_old_logs(_LOG_DIR)
    claim = None
    if not settings.text_mode:
        claim = claim_single_instance()     # held until the program ends
        if claim is None:
            print("Jarvis is already running and listening. "
                  "Use --text for a second one you can type to.")
            sys.exit(1)

    app = JarvisApp(settings)
    app.run()
