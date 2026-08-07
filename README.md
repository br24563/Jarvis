# J.A.R.V.I.S.

*Just A Rather Very Intelligent System*

A cross-platform (Windows · Linux · macOS), offline-first voice assistant.
Speech recognition runs entirely locally via [faster-whisper](https://github.com/SYSTRAN/faster-whisper),
speech synthesis uses [edge-tts](https://github.com/rany2/edge-tts), and
roughly 150 built-in commands are resolved through a deterministic
exact → prefix → fuzzy dispatcher — with an optional local-LLM (Ollama or
any OpenAI-compatible endpoint) fallback for anything it doesn't recognize.

## Features

- **Offline speech-to-text** — faster-whisper, no audio ever leaves your machine.
- **Natural TTS** — Microsoft Edge's neural voices, cached to disk so repeat
  phrases are instant.
- **~150 built-in commands** across time/date, system info, app & window
  control, web search, clipboard, file management, timers/reminders, notes,
  math & unit conversion, weather, and more (`help` lists them all).
- **Deterministic dispatch** — exact match → prefix match → fuzzy match
  (rapidfuzz), so common phrasing variations ("what's the time" / "tell me
  the time") just work without an LLM in the loop.
- **Optional AI fallback** — point it at a local Ollama model (or any
  OpenAI-compatible `/generate` endpoint) to answer anything outside the
  built-in command set.
- **Graceful degradation** — every OS-specific feature (window management,
  volume control, brightness, etc.) detects what's available on the current
  platform and falls back sensibly instead of crashing.
- **Text mode** — run the whole thing from a terminal, no microphone needed.

## Requirements

- Python 3.10+
- A working microphone (unless using `--text` mode)

**System packages**, per OS:

| OS      | Packages                                                              |
|---------|-------------------------------------------------------------------------|
| Linux   | `portaudio19-dev libportaudio2` (audio), `gnome-screenshot` (screenshots), `playerctl` (media keys), `wmctrl xdotool` (window mgmt), `pulseaudio-utils` (volume) |
| macOS   | `brew install portaudio`                                              |
| Windows | none required; install `pywin32` (see below) for native window management |

## Installation

```bash
git clone https://github.com/Brendan/jarvis.git
cd jarvis
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -r requirements.txt
# Windows, for native window management:
pip install -r requirements-windows.txt
```

Or as an editable package (installs the `jarvis` console command):

```bash
pip install -e .
```

## Usage

```bash
python -m jarvis                  # run normally, voice mode
jarvis                            # same, if installed via `pip install -e .`

python -m jarvis --text           # text-input mode, no microphone needed
python -m jarvis --no-wake        # skip the wake word, always listen
python -m jarvis --log DEBUG      # verbose logging

python -m jarvis --list-mics      # list available input devices
python -m jarvis --test-mic       # record 3s, report audio level + a test transcript
```

<details>
<summary>All CLI flags</summary>

| Flag             | Description                                            |
|-------------------|--------------------------------------------------------|
| `--text`          | Text-input mode (no microphone)                        |
| `--no-wake`       | Skip wake-word detection, always listen                |
| `--log LEVEL`     | `DEBUG` / `INFO` / `WARNING` / `ERROR` (default `INFO`) |
| `--model SIZE`    | Whisper model: `tiny` / `base` / `small` / `medium` / `large-v3` |
| `--device cpu\|cuda` | Inference device for Whisper                         |
| `--voice VOICE_ID`| Edge TTS voice, e.g. `en-US-AriaNeural`                 |
| `--mic INDEX`     | Microphone device index                                 |
| `--sensitivity N` | Mic energy threshold (lower = more sensitive)            |
| `--wake-word WORD`| Override the primary wake word (default `jarvis`)       |
| `--config PATH`   | Path to a `settings.json` to load/save                  |
| `--list-mics`     | List microphones and exit                                |
| `--test-mic`      | Record 3s, report levels + transcript, then exit         |

</details>

Say the wake word ("jarvis" by default) followed by a command, e.g.
*"Jarvis, what's the weather in Boston"* — or run with `--no-wake` to skip
that and just talk. Settings persist to `~/.jarvis/settings.json`; logs go
to `~/.jarvis/logs/`.

## Configuration

Edit `HF_TOKEN` near the top of `jarvis/deps.py` to add a (free) Hugging
Face token — this removes the "unauthenticated requests" warning and raises
Whisper's model-download rate limit. Everything else is configurable via
CLI flags or `~/.jarvis/settings.json` (see `jarvis/config.py` for every
available field, including AI-fallback settings).

## Project layout

The assistant is a single Python package, split by responsibility:

```
jarvis/
├── deps.py        # stdlib + optional third-party imports, platform flags, logging
├── config.py       # Settings — the single source of runtime configuration
├── models.py       # Command / JarvisState — core data types
├── tts.py          # edge-tts synthesis + pygame playback, with caching
├── stt.py           # sounddevice capture + faster-whisper transcription
├── dispatcher.py    # exact → prefix → fuzzy command resolution
├── utils.py          # OS-level helpers (volume, power, windows, clipboard, ...)
├── commands.py        # ~150 command implementations
├── registry.py         # wires trigger phrases to command implementations
├── timers.py             # background threads for timers & reminders
├── app.py                  # JarvisApp — the main voice/text event loop
└── cli.py                    # argument parsing, mic diagnostics, main()
```

`deps.py`, `utils.py`, and `commands.py` are consumed elsewhere via
`from .deps import *` / `from .utils import *` / `from .commands import *`
with an explicit `__all__` (or Python's default underscore-based privacy)
controlling exactly what's exported — a deliberate, narrow exception to
"avoid star imports," used here to keep the ~150 command implementations
free of repetitive per-symbol import lists.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

## Contributing

Issues and pull requests are welcome. Please keep new commands in
`jarvis/commands.py` following the existing `cmd_*(state, args) -> str`
signature, and register them in `jarvis/registry.py`.

## License

[MIT](LICENSE)
