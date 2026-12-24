# Changelog

## [Unreleased] — Memory, your day, and sturdiness

- **Memory**: "remember that ...", "what do you remember", "forget ...".
  ("Remember ..." used to take a note; say "take a note" for that.)
- **Lists**, **named timers**, and **repeating reminders** ("every weekday at 8").
- **Calendar** (read-only, by private iCal address), a heads-up before meetings,
  and a **daily briefing**, on request or at a set time.
- `--autostart on` starts Jarvis with your computer.
- **Nothing is lost**: files are replaced in one step with a copy kept. A damaged
  file used to be silently replaced by an empty one; now it is repaired, kept,
  and mentioned. Timers survive a restart, and missed alerts are caught up on.
- **Nothing goes quiet**: one bad reminder or audio hiccup used to stop all
  future alerts. Without internet the computer's own voice takes over. A lost
  microphone is announced once and picked up again when it returns.
- **Nothing freezes**: huge powers and factorials are refused; file search stops
  after a few seconds and lists the newest first.
- Errors are spoken in plain words instead of library messages.
- Deleting a note could delete two, because numbers were reused.
- One wrong value in `settings.json` no longer discards all the others, and
  `--config` saves to the file it loaded.
- Background noise is no longer heard as "Thank you."
- Only one Jarvis listens at a time. Logs older than two weeks are removed.

## [Unreleased] — Understanding and conversation

- **Claude understands what the built-in phrases don't**, and can use Jarvis's
  commands itself. Needs a sign-in; without one, everything works as before.
  Risky actions it chooses always need a spoken "yes".
- **Conversation**: replies start before they are finished, "stop" or the wake
  word cuts Jarvis off, and follow-ups need no wake word for 8 seconds.
- "Jarvis, <command>" now works in one breath with the wake-word model too.
- Timers understand "ten minutes" and "an hour and a half". "What's the weather
  in Boston", the README's own example, now works without AI.
- Reminders accept an exact date, and "tomorrow at 9am" no longer lands a day
  late when said after 9am.
- Background noise is measured at startup, not while the first command is being
  spoken. Ctrl-C now quits during silence.
- `--text` and `--no-wake` apply to one run. A single `--text` run used to turn
  voice mode off for good.
- An unanswered "are you sure?" expires after 15 seconds.
- Text mode works on a computer with no sound system instead of crashing at
  startup.
- "Disable AI" now turns every AI off, including Claude.
- Tests no longer write to the real `~/.jarvis` or need the network.

## [Unreleased] — Follow-up clarification flow + self-test diagnostic

- **New `ClarificationNeeded` mechanism** (`jarvis/models.py`): a command
  handler can raise this to ask a follow-up question instead of failing
  outright, with a `resume` closure that interprets the user's next
  utterance directly (it never needs to reconstruct or re-parse the
  original phrase — the closure already has whatever was successfully
  extracted the first time). Wired into `Dispatcher.dispatch()`/`_run()`
  via a new `JarvisState.pending_clarification` field, using the same
  "consumes exactly the next turn" pattern as the existing dangerous-command
  confirmation flow.
- **`cmd_reminder_set` now asks for a time instead of just failing** when
  none can be parsed (e.g. "remind me to call mom" → "What time should I
  remind you to call mom?"). Rewritten around `_finalize_reminder()`,
  shared by both the normal path and the clarification-resume path, so
  there's a single source of truth for actually creating the reminder.
- **Found and fixed a real, pre-existing bug in `_parse_reminder_time`**
  while building the above: `"3pm"` (no minutes) parsed as **3:00 AM**
  instead of PM. The am/pm regex capture group was assumed to always sit
  at index 3, which is only true for the pattern that also captures
  minutes (`"3:30pm"` worked correctly; bare `"3pm"`/`"9am"` etc. did not).
  Fixed by making each pattern specify its own am/pm group index. Verified
  against 3pm/9am/12pm/12am. This directly affects the new clarification
  flow's most common answer shape ("what time?" → "3pm"), which is how it
  was found.
- **New `--selftest` CLI flag**: checks Settings, the command registry,
  microphone availability, Whisper model load, TTS synthesis, pygame audio
  playback, the wake-word model, and (if enabled) the AI endpoint in one
  pass, printing a clear PASS/FAIL/SKIP report. Checks that are optional by
  design (mic, wake-word model, AI endpoint) never affect the exit code;
  genuine failures (Whisper, TTS, pygame, the command registry itself) do.
  Exit code 0/1, safe to use in a script.
- Added `tests/test_selftest.py`, `tests/test_clarification.py`, and
  `tests/test_reminder_time_ampm_fix.py`.

## [Unreleased] — Wake-word reliability fixes (P0 + P1)

Found during a follow-up review of the wake-word feature above — all four
are either in the new code or exposed by it, not pre-existing (except
where noted).

- **Fixed a busy-loop / CPU-pinning risk when the audio device fails
  mid-session.** `STTEngine._open_stream()` has no retry/backoff, so a
  caller that just checks its return value and loops can spin with zero
  delay. `listen_for_wake_word()` returned `False` instantly (no blocking
  read at all) on an open failure, and `_record_phrase()` silently
  returned `None` (indistinguishable from the normal "no speech this
  cycle" case) on the same failure — both meant a caller's `while ...:
  ...; continue` loop could pin a CPU core with no backoff at all if the
  mic disconnected or the audio backend hiccuped mid-session. This also
  affected the pre-existing always-listen/transcript-matching loops, not
  just the new wake-model one. Fixed by adding a new `AudioDeviceError`
  exception (raised by `_record_phrase()` for genuine device failures,
  distinct from the normal `None`-for-no-speech case) which the existing
  `_handle_listen_error()` backoff now correctly catches, plus an explicit
  1s sleep in `listen_for_wake_word()` before returning `False` on an open
  failure. Verified: 3 calls against a simulated broken device now take
  ~3s (real backoff) instead of near-zero (busy-loop).
- **Fixed the wake-word model going silently, permanently unresponsive if
  it dies mid-session.** If `WakeWordEngine.process_chunk()` hits an
  unexpected error (e.g. the real openwakeword API differing from what
  was coded against), it disables itself — but `_run_voice_loop_wake_model()`
  never checked for that, so it would just keep calling
  `listen_for_wake_word()` forever, which now (per the fix above) returns
  `False` every ~1s forever, with only a `log.debug` line (invisible at
  the default log level) marking what happened. Jarvis would stop
  responding to the wake word for the rest of the session with no visible
  sign anything broke. Now checks `wake_engine.available` after every poll
  and, if it's gone False, logs a loud warning, prints a console message,
  and permanently switches to `_run_voice_loop_transcript_matching()` for
  the rest of the run.
- **Added a CI job that installs and tests against the REAL openwakeword
  package**, not just the fake stand-in `tests/test_wakeword.py` uses. New
  `tests/test_wakeword_real.py` (skipped via `importorskip` unless
  openwakeword is actually installed) and a `wakeword-integration` job in
  `.github/workflows/ci.yml` that installs `requirements-wakeword.txt` and
  runs it — the only place a real API mismatch (method names, `.predict()`
  signature, whether `.reset()` even exists) would get caught
  automatically instead of silently degrading for a real user.
- **Fixed `JarvisApp._prewarm()` writing to `TTSEngine._mem_cache` without
  holding `state.tts_lock`**, inconsistent with the locking discipline
  used everywhere else in `TTSEngine` — the background prewarm thread and
  a concurrent `speak()` call (very likely at startup, since the greeting
  is spoken almost immediately) could race on the cache dict and on
  writing the same cache file. Now holds the same lock `TTSEngine.speak()`
  uses. Verified with a 20-thread stress test against the real lock object
  that no overlapping access is possible.
- Added `tests/test_p0_wakeword_reliability.py`.

## [Unreleased] — Low-cost wake-word detection (openWakeWord)

- **New optional wake-word engine.** Previously, voice mode always ran a
  full VAD phrase-capture + Whisper transcription on every utterance just
  to check the resulting text for the wake word — meaning any nearby
  speech not directed at Jarvis still cost a full transcription. Added
  `jarvis/wakeword.py` wrapping [openWakeWord](https://github.com/dscripka/openWakeWord)
  (free, MIT-licensed, fully local/offline, no account or API key), which
  ships a pretrained `hey_jarvis` model. When installed, `STTEngine.listen_for_wake_word()`
  continuously scans small (~80ms) audio chunks through a cheap ONNX
  classifier, and Whisper only runs once a wake word actually fires.
- **Fully backward compatible / opt-in.** `openwakeword` is not in
  `requirements.txt` — install it via `requirements-wakeword.txt` or the
  `wakeword` extra (`pip install -e .[wakeword]`). Without it (or with
  `--no-wakeword-model` / `wakeword_model_enabled=False`), Jarvis
  automatically falls back to the original transcribe-then-match-text
  behavior; `_run_voice_loop` now cleanly branches into three paths
  (always-listen, wake-model, transcript-matching) rather than mixing the
  logic together.
- New settings: `wakeword_model_enabled`, `wakeword_model_name`
  (default `"hey_jarvis"`), `wakeword_threshold`. New CLI flags:
  `--no-wakeword-model`, `--wakeword-model`, `--wakeword-threshold`.
- Added `tests/test_wakeword.py`, covering both the graceful-fallback path
  (openwakeword absent — the default CI scenario) and the detection logic
  itself against a fake standing in for the real package's API shape.
- **Known limitation:** this was built and verified against a faithful
  stand-in for openWakeWord's API (`Model(wakeword_models=[...])`,
  `.predict()`, `.reset()`), not the real package or real microphone
  hardware, since neither is available in the environment this was
  developed in. The control flow, fallback behavior, and config plumbing
  are verified; real-world detection accuracy and the exact current
  openWakeWord API surface are not — worth a real-hardware smoke test.

## [Unreleased] — P2 fixes

- **Replaced the `eval()`-based calculator with a safe AST evaluator.**
  `cmd_calculate` previously called `eval()` (with an empty `__builtins__`
  and a letter-blocking regex as the only guards) to evaluate arithmetic
  typed or spoken by the user. New `_safe_calc()` / `_safe_calc_eval()`
  parse the expression with `ast.parse(..., mode="eval")` and walk the
  resulting tree by hand, allowing only numeric literals, `+ - * / // % **`,
  unary `+`/`-`, parentheses, and a single-argument `sqrt(x)` call — there
  is no `eval`/`exec` call anywhere in the path, so there is no sandbox to
  escape from regardless of how the input string is built. Verified against
  several classic eval-sandbox-escape payloads
  (`__import__('os').system(...)`, `().__class__.__bases__[0]`, etc.) in
  `tests/test_p2_fixes.py` — all rejected without executing.
- **Fixed "square root of X" always failing inside `cmd_calculate`.** The
  old code replaced the phrase with the bare text `math.sqrt` (no
  parentheses, no argument), so "square root of 16" became the invalid
  expression `math.sqrt 16` and silently fell through to "Could not
  evaluate" every time — reachable via e.g. "calculate square root of 16".
  The phrase is now captured into a proper `sqrt(16)` call before any other
  substitution runs.
- **URL query strings are now percent-encoded.** `cmd_search_web`,
  `cmd_youtube`, `cmd_maps`, `cmd_translate`, `cmd_news`, `cmd_weather`, and
  `cmd_wikipedia` built query strings with plain `"+".join(args)`, so
  punctuation in a query (`&`, `#`, `%`, etc.) could produce a malformed
  URL or inject an unintended extra query parameter. New shared
  `_url_query()` helper uses `urllib.parse.quote_plus`; Wikipedia keeps its
  `_`-for-spaces convention via `urllib.parse.quote(..., safe="_")`.
- Added `tests/test_p2_fixes.py`.

## [Unreleased] — P1 fixes

- **TTS disk cache now survives process restarts.** `TTSEngine._cache_path()`
  keyed cache files with the builtin `hash(text)`, which Python randomizes
  per-process by default (`PYTHONHASHSEED`) — so the same phrase got a
  different filename every run and the on-disk cache never actually hit
  across restarts, contrary to the README's "cached to disk so repeat
  phrases are instant" claim. Replaced with a stable `hashlib.sha256`-based
  key (`_tts_cache_key()`). Also added a `tts_cache_max_files` setting
  (default 500) with LRU-by-mtime eviction, since the old bug meant stale
  cache files never got cleaned up and would otherwise grow unbounded now
  that the cache actually persists.
- **Fixed a lost-update race on timers and reminders.** The background
  `_timer_monitor` / `_reminder_monitor` threads and the main-thread
  `cmd_timer_*` / `cmd_reminder_*` handlers both did read-modify-write
  cycles on the same shared list/cache with no synchronisation — two
  overlapping writes could silently drop a newly-added timer/reminder or a
  cancellation. Added `JarvisState.timers_lock` / `reminders_lock` and wrapped
  every read-modify-write site (both command handlers and the monitor
  threads) in the appropriate lock. Verified with a 100-thread concurrent
  stress test (`tests/test_p1_fixes.py`) that previously would have lost
  updates and now doesn't.
- **AI fallback now actually supports OpenAI-compatible endpoints**, not
  just Ollama, as the README already claimed. `cmd_ask_ai`'s response
  parsing only understood Ollama's `/api/chat` shape
  (`{"message": {"content": ...}}`) and would silently return "No response
  from AI." against a real OpenAI-compatible server. New `_extract_ai_reply()`
  helper also understands the `{"choices": [{"message": {"content": ...}}]}`
  shape (and the older `{"choices": [{"text": ...}]}` completion shape).
- Added `tests/test_p1_fixes.py` and `tests/test_ai_fallback.py`.

## [Unreleased] — P0 security/safety fixes

- **Dangerous commands now require explicit confirmation.** Previously
  `settings.confirm_dangerous` existed but `Dispatcher._invoke()` never
  actually enforced it — shutdown, restart, recursive file deletion, kill
  process, and clear-all-notes ran instantly on a single (possibly
  misheard) phrase. `Dispatcher.dispatch()` now stages any `dangerous=True`
  command and requires an explicit "yes"/"confirm" as the very next
  utterance; anything else (including an unrelated new command) cancels it.
  See `JarvisState.pending_confirmation`.
- **`run command` / `execute` / `shell` is now flagged `dangerous=True`.**
  It runs arbitrary shell text via `subprocess.run(shell=True)` and
  previously had no safety gate at all — reachable by simply typing or
  saying "shell <command>". It now goes through the same confirmation gate
  as above.
- **Removed `shell=True` from the "open app" fallback path.**
  `_open_application()` receives raw user text whenever the requested app
  isn't in the known `_APP_MAP`, and was passing it straight to
  `subprocess.Popen(name_or_exe, shell=True)` on Windows (and a narrower
  shell-interpolated path on Linux via `gtk-launch`/`snap`) — shell
  metacharacters like `&&` would be interpreted rather than treated as an
  invalid program name. Rewritten to use list-argument subprocess calls
  (`shell=False`, the default) throughout, with `os.startfile()` as the
  Windows fallback for apps not found via `PATH`.
- Added `tests/test_p0_fixes.py` covering all three fixes.

## [1.1.0] — Repository restructure

- Split the single 5,000-line `jarvis1.1.py` script into a proper `jarvis/`
  package (`deps`, `config`, `models`, `tts`, `stt`, `dispatcher`, `utils`,
  `commands`, `registry`, `timers`, `app`, `cli`) with no behavioural
  changes — same ~150 commands, same dispatch logic.
- Added `README.md`, `LICENSE` (MIT), `pyproject.toml`, `requirements*.txt`,
  `.gitignore`, a GitHub Actions CI workflow, and a `tests/` suite.
- Removed a duplicated `if __name__ == "__main__":` guard block that had
  been accidentally pasted twice at the end of the original script.
- Fixed a corrupted regex in the reminder-time parser: literal control
  characters (backspace / SOH / STX / ETX bytes) had ended up in place of
  `\b` word-boundary and `\1`/`\2`/`\3` backreference escapes, likely from
  an encoding mishap when the original file was authored. This silently
  broke normalisation of Whisper mis-transcriptions like "225 pm" →
  "2:25 pm".
- Fixed a mismatched-quote bug in `cmd_disk` that caused it to return a
  literal garbage string instead of the joined per-partition disk report.
- Fixed a missing import (`log`) in the new `registry.py` module surfaced
  by static analysis during the split.
- Added `python -m jarvis` and a `jarvis` console-script entry point
  (`pip install -e .`) as ways to run the assistant, alongside the
  original `python jarvis.py` style invocation.

## [1.1] — Prior history (single-file script)

Original single-file `jarvis1.1.py`: offline Whisper STT, Edge TTS,
~150 commands, deterministic exact/prefix/fuzzy dispatch, optional AI
fallback. See git history for details predating the restructure.
