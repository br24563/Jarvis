# J.A.R.V.I.S.

*Just A Rather Very Intelligent System*

A cross-platform (Windows · Linux · macOS) voice assistant you can talk to normally.
Speech recognition runs entirely locally via [faster-whisper](https://github.com/SYSTRAN/faster-whisper),
speech synthesis uses [edge-tts](https://github.com/rany2/edge-tts), and
roughly 150 built-in commands act on your computer. Simple commands run
instantly; everything else is understood by Claude, which can use those same
commands itself. Without an AI, Jarvis still works on its built-in phrases.

## Features

- **Understands ordinary speech** — "open Spotify and turn it up a bit" does
  both. Ask questions, change your mind, refer back to what you just said.
  See [Connecting Claude](#connecting-claude).
- **A real conversation** — it starts talking before the answer is finished,
  you can cut it off with "stop" or its name, and for 8 seconds after a reply
  you can follow up without the wake word.
- **Remembers** — your preferences and people, shopping and to-do lists, timers
  and reminders all survive a restart. See [Memory and lists](#memory-and-lists).
- **Knows your day** — reads your calendar, warns you before meetings, and gives
  you a daily briefing. See [Your day](#your-day).
- **Hard to break** — your data is never half-written, a lost microphone or
  connection is noticed and recovered from, and without internet it speaks with
  the computer's own voice.
- **Asks first** — anything the AI wants to do that deletes, shuts down, runs a
  program or presses keys needs your "yes", every time.
- **Offline speech-to-text** — faster-whisper, no audio ever leaves your machine.
- **Low-cost wake-word detection** — [openWakeWord](https://github.com/dscripka/openWakeWord)
  (free, MIT-licensed, fully local) continuously scans audio with a cheap
  classifier instead of running full Whisper transcription on everything
  said nearby; falls back automatically to transcript matching if it isn't
  installed. See [Wake-word detection](#wake-word-detection) below.
- **Natural TTS** — Microsoft Edge's neural voices, cached to disk so repeat
  phrases are instant.
- **~150 built-in commands** across time/date, system info, app & window
  control, web search, clipboard, file management, timers/reminders, notes,
  math & unit conversion, weather, and more (`help` lists them all).
- **Deterministic dispatch** — exact match → prefix match → fuzzy match
  (rapidfuzz), so common phrasing variations ("what's the time" / "tell me
  the time") just work without an AI in the loop.
- **Optional local AI** — a local Ollama model (or any OpenAI-compatible
  endpoint) can answer questions instead of Claude; it can't use commands.
- **Graceful degradation** — every OS-specific feature (window management,
  volume control, brightness, etc.) detects what's available on the current
  platform and falls back sensibly instead of crashing.
- **Text mode** — run the whole thing from a terminal, no microphone needed.
- **Follow-up clarification** — a command that's missing something (e.g.
  "remind me to call mom" with no time) asks a follow-up question instead
  of just failing; answering it on your next turn completes the original
  command.
- **`--selftest` diagnostic** — checks every subsystem (settings, command
  registry, mic, Whisper, TTS, audio playback, wake-word model, AI
  endpoint) in one pass and reports exactly what's wrong, if anything.

## Requirements

- Python 3.10+
- A working microphone (unless using `--text` mode)

**System packages**, per OS:

| OS      | Packages                                                              |
|---------|-------------------------------------------------------------------------|
| Linux   | `portaudio19-dev libportaudio2` (audio), `gnome-screenshot` (screenshots), `playerctl` (media keys), `wmctrl xdotool` (window mgmt), `pulseaudio-utils` (volume), `espeak-ng` (voice without internet) |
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
# Optional, for faster/cheaper wake-word detection (see below):
pip install -r requirements-wakeword.txt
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
python -m jarvis --selftest       # check every subsystem and report pass/fail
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
| `--no-wakeword-model` | Force text-transcript wake-word matching even if openwakeword is installed |
| `--wakeword-model NAME` | openwakeword model name (default `hey_jarvis`)     |
| `--wakeword-threshold FLOAT` | Wake-word confidence threshold, 0.0-1.0 (default `0.5`) |
| `--ai auto\|claude\|local\|off` | Which AI understands what the built-in phrases don't (default `auto`) |
| `--add-calendar` / `--remove-calendars` | Connect a calendar / forget all of them, then exit |
| `--autostart on\|off` | Start Jarvis when you sign in to your computer, then exit |
| `--config PATH`   | Path to a `settings.json` to load/save                  |
| `--list-mics`     | List microphones and exit                                |
| `--test-mic`      | Record 3s, report levels + transcript, then exit         |
| `--selftest`      | Check every subsystem and report pass/fail; exit code 0 if all critical checks pass |

</details>

Say the wake word ("jarvis" by default) followed by a command, e.g.
*"Jarvis, what's the weather in Boston"* — or run with `--no-wake` to skip
that and just talk. Say it in one breath, or say "Jarvis" and wait for "Yes?".
Settings persist to `~/.jarvis/settings.json`; logs go
to `~/.jarvis/logs/`.

## Connecting Claude

Sign in once on the computer Jarvis runs on:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Then check it, which costs nothing:

```bash
python -m jarvis --selftest
```

This needs a Claude Console account, which is billed for use and is separate from
a claude.ai subscription. Jarvis never stores the key. The default model,
`claude-opus-5-6`, requires 30-day data retention on your account.

Settings in `~/.jarvis/settings.json`:

| Setting | Default | Meaning |
|---|---|---|
| `ai_provider` | `auto` | `auto` (Claude if signed in, else the local model if `ai_enabled`), `claude`, `local`, `off` |
| `ai_claude_model` | `claude-opus-5-6` | A smaller model such as `claude-haiku-5-5` is cheaper and quicker, but less capable |
| `ai_effort` | `low` | `medium` or `high` think longer before answering |
| `ai_web_search` | `true` | Let it look things up online (billed per search, at most 3 per request) |
| `follow_up_seconds` | `8.0` | How long to listen after a reply; `0` always requires the wake word |

**What leaves your computer.** Never the sound of your voice: speech recognition
is local. With Claude on, the text of each request that isn't a simple command,
the recent conversation, and the results of commands it uses (for example your
clipboard, if you ask about it) go to Anthropic. The text of everything Jarvis
says goes to Microsoft, whose online voices it uses. Say "disable AI" to stop
the first.

**What it may do on its own.** It can use Jarvis's commands, but only you can
approve deleting, forgetting, emptying the trash, shutting down, restarting, sleeping,
closing processes, running shell commands, pressing keys, pasting, clicking, or
opening an app Jarvis doesn't know. The question always names the exact target.

**Interrupting on loudspeakers.** There is no echo cancellation, so a loud
Jarvis can drown out your "stop". Headphones, a lower volume or the
[wake-word model](#wake-word-detection) help.

## Memory and lists

| Say | What happens |
|---|---|
| "Remember that I like my coffee black" | Kept for good, on this computer |
| "What do you remember?" / "Forget that I like coffee" | Shows or removes it |
| "Forget everything" | Removes all of it, after a "yes" |
| "Add milk and eggs to my shopping list" | Any list name works |
| "What's on my shopping list?" / "Remove milk from my shopping list" | |
| "Set a timer for ten minutes for the pasta" / "How long is left?" | Named timers |
| "Remind me every weekday at 8 to take my pills" | Also "every day", "every Tuesday", "on Friday at 2", "in half an hour" |

With Claude on, it also remembers lasting things you mention, and what it
remembers is sent along at the start of each conversation.

## Your day

Connect a calendar once. Google, Outlook and Apple calendars all offer a private
iCal address, and Jarvis tells you where to find it:

```bash
python -m jarvis --add-calendar
```

Then ask "What's on tomorrow?", "When is my next meeting?" or "Brief me". Jarvis
can read your calendar but not change it. Changes can take a while to arrive;
with Google it can be hours. Anyone with that address can read your calendar, so
Jarvis keeps it in its own private file and never shows, logs or sends it. The
events themselves go to Anthropic when you ask Claude about them.

| Setting | Default | Meaning |
|---|---|---|
| `briefing_time` | empty | `"08:00"` gives the briefing by itself every day |
| `briefing_weekdays_only` | `false` | Not at weekends |
| `meeting_heads_up_minutes` | `10` | How long before a meeting to speak up; `0` for never |
| `home_location` | empty | Your town, for the weather; otherwise guessed from your connection |

To have Jarvis start with your computer:

```bash
python -m jarvis --autostart on
```

## Wake-word detection

By default, voice mode transcribes every utterance with Whisper and checks
the text for the wake word — simple and dependency-free, but it means any
nearby speech not directed at Jarvis still costs a full transcription.

Installing [openWakeWord](https://github.com/dscripka/openWakeWord) (free,
MIT-licensed, fully local/offline, no account or API key) switches to a much
cheaper continuous audio-level classifier — it ships a pretrained
`hey_jarvis` model, so it works out of the box with the default wake word:

```bash
pip install -r requirements-wakeword.txt
# or: pip install -e .[wakeword]
```

With it installed, Whisper only runs once the wake word actually fires,
rather than on every utterance. Nothing else changes — it's detected and
used automatically. To force the old behavior (e.g. to compare, or if
detection seems less reliable for your wake word), pass `--no-wakeword-model`
or set `wakeword_model_enabled: false` in `settings.json`.

openWakeWord's bundled pretrained models are wake-phrase-specific (there's
no generic "any word" mode); if you set a custom `--wake-word`, audio-level
detection won't automatically retrain for it and text-transcript matching
will be used instead unless you also point `--wakeword-model` at one of
openWakeWord's other bundled models (`alexa`, `hey_mycroft`, `hey_rhasspy`).

## Follow-up clarification

A command that's missing required information asks for it instead of just
failing. For example:

```
You: remind me to call mom
Jarvis: What time should I remind you to call mom? For example: '3pm' or 'in 30 minutes'.
You: 3pm
Jarvis: Reminder #1 set for 03:00 PM: call mom.
```

No wake word is needed for the answer; after 15 seconds of silence the question
is dropped. The follow-up window is a single turn: if you say something unrelated
instead of answering, the original command is dropped rather than treating
your new message as both an answer and a new command — the same
fail-closed philosophy as the dangerous-command confirmation flow (see
`jarvis/models.py`'s `ClarificationNeeded`).

## Configuration

Edit `HF_TOKEN` near the top of `jarvis/deps.py` to add a (free) Hugging
Face token — this removes the "unauthenticated requests" warning and raises
Whisper's model-download rate limit. Everything else is configurable via
CLI flags or `~/.jarvis/settings.json` (see `jarvis/config.py` for every
available field).

## Project layout

The assistant is a single Python package, split by responsibility:

```
jarvis/
├── deps.py        # stdlib + optional third-party imports, platform flags, logging
├── config.py       # Settings — the single source of runtime configuration
├── models.py       # Command / JarvisState — core data types
├── tts.py          # edge-tts synthesis + pygame playback, with caching
├── stt.py           # sounddevice capture + faster-whisper transcription
├── conversation.py    # whose turn it is: wake word, follow-ups, interruptions
├── brain.py            # Claude, with Jarvis's commands as its tool
├── memory.py           # lasting facts and lists
├── agenda.py           # calendar, meeting reminders, daily briefing
├── when.py             # "every weekday at 8", "in half an hour"
├── storage.py          # saving data safely and repairing it
├── local_voice.py      # the computer's own voice, for when there's no internet
├── startup.py          # start with the computer, run only once
├── speech.py            # speaks an answer while it is still being written
├── wakeword.py       # optional openWakeWord audio-level wake-word detection
├── dispatcher.py    # instant command, AI, or matching; asks before risky actions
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
