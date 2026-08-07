# Changelog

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
