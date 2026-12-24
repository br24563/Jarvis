# Understanding and Conversation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Jarvis understands ordinary speech, uses its own commands to act on it, and can be interrupted and followed up.

**Architecture:** `Brain` runs a streaming tool loop whose one action tool goes back through `Dispatcher`. `SpeechStream` turns streamed text into sentences for `TTSEngine`. `VoiceLoop` owns the microphone on the main thread and runs each request on a worker, so it can hear an interruption.

**Tech Stack:** Python 3.10+, `anthropic` SDK, existing faster-whisper / edge-tts / pygame / openWakeWord.

**Spec:** `docs/superpowers/specs/2026-12-24-understanding-and-conversation-design.md`

## Global Constraints

- `anthropic` is imported optionally; Jarvis starts and works without it.
- No API key in settings, logs, or output.
- AI-chosen commands always go through `Dispatcher.run_for_ai`.
- Message history is append-only within a conversation.
- Only the main thread reads the microphone stream or uses Whisper.
- Tests use fakes: no network, microphone or speakers.

## Review Focus

- A "yes" long after the question: must not run the old command (Task 5).
- Two dangerous commands in one request: only the first is staged (Task 2).
- Connection lost after a command already ran: must not run it again (Task 3).
- Jarvis saying "stop" or "Jarvis" itself: must not interrupt itself (Task 5).
- A timer firing while Jarvis waits or talks: heard, and can be silenced (Task 5).

---

### Task 1: Settings, wording fixes

**Files:** modify `jarvis/config.py`, `jarvis/utils.py`, `jarvis/registry.py`, `jarvis/deps.py`, `requirements.txt`, `pyproject.toml`; test `tests/test_everyday_phrases.py`

**Produces:** settings `ai_provider="auto"`, `ai_claude_model="claude-opus-5-6"`, `ai_effort="low"`, `ai_web_search=True`, `follow_up_seconds=8.0`; `Settings.TRANSIENT = ("text_mode", "always_listen")`; `parse_spoken_duration(text) -> tuple[int | None, bool]` (seconds, whole text understood); `deps.anthropic` (module or `None`).

- [x] Failing tests: "ten minutes" 600, "an hour and a half" 5400, "half an hour" 1800, "twenty five minutes" 1500, "10 minutes to check the oven" gives (600, False); "what's the weather in Boston" and "weather in Boston" reach `weather` with `["boston"]`; `text_mode=True` is not in the saved file and is ignored on load.
- [x] Implement, run, commit.

### Task 2: Routing and the confirmation gate

**Files:** modify `jarvis/dispatcher.py`, `jarvis/models.py`, `jarvis/commands.py`; test `tests/test_ai_routing.py`

**Produces:** `Dispatcher.brain` (or `None`); `Dispatcher.dispatch(text, on_text=None) -> str`; `Dispatcher.run_for_ai(name, arguments) -> AiCommandResult(text, ok, needs_confirmation)`; `Dispatcher.cancel_pending()`; `JarvisState.conversation_over: bool`; `class BrainUnavailable(Exception)`.

- [x] Failing tests: "what is the capital of France", "remember that I like tea", "open spotify and play some jazz" go to the brain; "time", "set a timer for ten minutes", "open calculator", "calculate 2 + 2", "type hello" do not; brain unavailable falls back to old matching, then to its message; dangerous, extra-gated, unknown-app and non-folder commands stage even with `confirm_dangerous=False`; the question names the target; second staging refused; unknown command is an error result; typed line breaks removed; "disable ai" sets `off`.
- [x] Implement, run, commit.

### Task 3: Brain

**Files:** create `jarvis/brain.py`; test `tests/test_brain.py`

**Consumes:** `run_for_ai`, `BrainUnavailable`.
**Produces:** `Brain(state, run_command, client=None)`; `.available`; `.ask(text, on_text) -> str`; `.note(query, response)`; `.cancel()` (a cancelled `ask` runs nothing more, even if it is still waiting on the network); `create_brain(state, dispatcher) -> Brain | None`.

- [x] Failing tests against the real SDK and a local fake HTTP server: streamed text; two tools in one reply give one user message with both results; confirmation ends the turn with the question and no further request; interrupted, failed and staged turns are rebuilt as text; second turn's messages start with the first turn's unchanged; error before any command raises `BrainUnavailable`, after one returns a spoken message; `pause_turn` resumes; `refusal` and `max_tokens` run no tools; `end_conversation` sets `conversation_over`; bad tool input gives an error result; the key is not in any log record.
- [x] Implement, run, commit.

### Task 4: Streaming, interruptible speech

**Files:** create `jarvis/speech.py`; modify `jarvis/tts.py`; test `tests/test_speech.py`

**Produces:** `SentenceBuffer.feed(str) -> list[str]`, `.flush() -> list[str]`; `clean_for_speech(str) -> str`; `SpeechStream(tts).feed/finish/wait`; `TTSEngine.busy`, `.now_saying`, `.interrupt()`.

- [x] Failing tests: "It is 3.5 degrees. Dr. Smith agrees." is two sentences; markdown and links dropped; first sentence plays before the text ends; order kept; `interrupt()` stops current and queued sentences but not later speech; a failed sentence does not block the next; muted is silent.
- [x] Implement, run, commit.

### Task 5: Voice loop

**Files:** create `jarvis/conversation.py`; modify `jarvis/stt.py`, `jarvis/app.py`; test `tests/test_voice_loop.py`; port the engine-dies test in `tests/test_p0_wakeword_reliability.py`

**Consumes:** `TTSEngine.busy/now_saying/interrupt`, `Dispatcher.cancel_pending`, `Brain.cancel`.
**Produces:** `STTEngine.listen_once(onset_timeout=None, abort=None)`, `STTEngine.listen_for_wake_word(engine, abort=None)`, `STTEngine.listen_for_interrupt(is_busy, now_saying, wake_engine) -> "stop" | "wake" | None`; `classify_interrupt(heard, saying, wake_words)`; `VoiceLoop(state, stt, tts, wake_engine, handle, cancel_pending).run()`.

- [x] Failing tests: follow-up without wake word; window closing returns to wake word and drops a pending yes; "stop" silences without a new request; wake word silences then listens; own words ignored; alert while waiting can be stopped; engine dying switches to transcript matching; device errors back off.
- [x] Implement, run, commit.

### Task 6: Checks, docs, end-to-end

**Files:** modify `jarvis/cli.py`, `README.md`, `CHANGELOG.md`; test `tests/test_selftest.py`

- [x] `--selftest` reports whether the AI is signed in, without spending money; `--ai` picks the provider for one run.
- [x] Re-run the 32-phrase probe, text mode as a real process against the fake server, and the full suite. Review the whole diff. Commit and push.
