"""The computer's own voice, for when Microsoft's online voices can't be
reached. Plainer, but Jarvis isn't struck dumb by a lost connection.

macOS and Windows have one built in; Linux needs espeak-ng.
"""
from __future__ import annotations

from .deps import IS_MACOS, IS_WINDOWS, os, pathlib, shutil, subprocess

_POWERSHELL = """
Add-Type -AssemblyName System.Speech
$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer
$voice.SetOutputToWaveFile($env:JARVIS_SPEECH_OUT)
$voice.Speak([IO.File]::ReadAllText($env:JARVIS_SPEECH_IN, [Text.Encoding]::UTF8))
$voice.Dispose()
"""


def available() -> bool:
    if IS_WINDOWS:
        return shutil.which("powershell") is not None
    if IS_MACOS:
        return shutil.which("say") is not None
    return _espeak() is not None


def _espeak() -> str | None:
    return shutil.which("espeak-ng") or shutil.which("espeak")


def synthesize(text: str, out: pathlib.Path) -> None:
    """
    Write `text` as speech to `out` (a .wav file). Raises on failure.

    The text goes through a file, never the command line, so nothing in it can
    be taken for an option or a command.
    """
    source = out.with_suffix(".txt")
    source.write_text(text, encoding="utf-8")
    env = None
    try:
        if IS_WINDOWS:
            command = ["powershell", "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL]
            env = {**os.environ, "JARVIS_SPEECH_IN": str(source), "JARVIS_SPEECH_OUT": str(out)}
        elif IS_MACOS:
            command = ["say", "-f", str(source), "-o", str(out), "--data-format=LEI16@22050"]
        else:
            espeak = _espeak()
            if espeak is None:
                raise RuntimeError("no local voice; install espeak-ng")
            command = [espeak, "-f", str(source), "-w", str(out), "-s", "165"]
        result = subprocess.run(command, env=env, capture_output=True, timeout=30)
        if result.returncode != 0 or not out.exists() or out.stat().st_size < 100:
            raise RuntimeError(f"local voice failed with code {result.returncode}")
    finally:
        source.unlink(missing_ok=True)
