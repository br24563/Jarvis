"""Command-line entry point: argument parsing, microphone diagnostics
(``--list-mics`` / ``--test-mic``), and ``main()``.
"""
from __future__ import annotations

from .deps import (
    argparse, textwrap, sys, pathlib, logging, log, sd, np, WhisperModel,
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

    app = JarvisApp(settings)
    app.run()
