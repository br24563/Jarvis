"""Settings, the offline voice, imagined words, startup, and freezes."""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import subprocess
import sys
import time
import types

import pytest
import requests

import jarvis.commands as c
import jarvis.local_voice as local_voice
import jarvis.startup as startup
from jarvis.config import Settings
from jarvis.stt import STTEngine
from test_speech import FakeTTS


# ── Settings ─────────────────────────────────────────────────────────────────

def test_a_wrong_value_costs_only_itself(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({
        "follow_up_seconds": "eight", "ai_effort": "hihg", "tts_cache_max_files": True,
        "wake_words": [], "mic_index": "2", "http_timeout": None, "nonsense": 1,
        "tts_voice": "en-GB-RyanNeural", "wakeword_threshold": 1}))
    s = Settings.load(p)
    assert (s.follow_up_seconds, s.ai_effort, s.tts_cache_max_files, s.http_timeout) == (
        8.0, "low", 500, 10)
    assert s.wake_words[0] == "jarvis" and s.mic_index == 2
    assert s.tts_voice == "en-GB-RyanNeural" and s.wakeword_threshold == 1.0


def test_settings_go_back_where_they_came_from(tmp_path):
    from jarvis.storage import data_file
    p = tmp_path / "mine.json"
    p.write_text('{"tts_voice": "en-GB-RyanNeural"}')
    s = Settings.load(p)
    s.http_timeout = 20
    s.save()
    assert json.loads(p.read_text())["http_timeout"] == 20
    assert not data_file("settings.json").exists()


def test_damaged_settings_are_restored(tmp_path):
    p = tmp_path / "s.json"
    s = Settings()
    s.tts_voice = "en-GB-RyanNeural"
    s.save(p)
    p.write_text('{"tts_voice": "en-')
    assert Settings.load(p).tts_voice == "en-GB-RyanNeural"


# ── Voice without internet ───────────────────────────────────────────────────

@pytest.fixture()
def offline_tts(state, monkeypatch):
    tts = FakeTTS(state)
    tts.tries = 0

    async def no_net(text, out):
        tts.tries += 1
        raise OSError("no internet")
    tts._synthesize = no_net
    monkeypatch.setattr(local_voice, "available", lambda: True)
    monkeypatch.setattr(local_voice, "synthesize", lambda t, out: out.write_text("local " + t))
    return tts


def test_local_voice_takes_over_and_online_is_not_retried_every_time(offline_tts, state):
    offline_tts.speak("One.")
    offline_tts.speak("Two.")
    assert offline_tts.played == ["local One.", "local Two."]
    assert offline_tts.tries == 1
    offline_tts._offline_until = 0
    offline_tts.speak("Three.")
    assert offline_tts.tries == 2
    assert list(state.settings.cache_dir.iterdir()) == []


def test_an_online_voice_that_hangs_is_given_up_on(offline_tts, monkeypatch):
    import jarvis.tts as mod
    monkeypatch.setattr(mod, "ONLINE_TIMEOUT", 0.05)

    async def hang(text, out):
        await asyncio.sleep(30)
    offline_tts._synthesize = hang
    t = time.monotonic()
    offline_tts.speak("One.")
    assert offline_tts.played == ["local One."] and time.monotonic() - t < 2


@pytest.mark.skipif(sys.platform != "linux" or not local_voice._espeak(), reason="needs espeak-ng")
def test_the_real_local_voice(tmp_path):
    import wave
    out = tmp_path / "a.wav"
    local_voice.synthesize('--help "; touch pwned; $(touch pwned) hello', out)
    with wave.open(str(out)) as w:
        assert w.getnframes() / w.getframerate() > 0.5
    assert [p.name for p in tmp_path.iterdir()] == ["a.wav"]


# ── Hearing ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,doubt,heard", [
    ("Thank you.", 0.7, ""), ("Thanks for watching!", 0.5, ""), ("Thank you.", 0.05, "Thank you."),
    ("Turn it up", 0.7, "Turn it up"),
])
def test_imagined_words_are_dropped(state, text, doubt, heard):
    stt = STTEngine.__new__(STTEngine)
    stt.state, stt.cfg = state, state.settings
    seg = types.SimpleNamespace(text=text, no_speech_prob=doubt)
    state.whisper_model = types.SimpleNamespace(transcribe=lambda *a, **k: (iter([seg]), None))
    assert stt._transcribe(None) == heard


# ── Freezes and wording ──────────────────────────────────────────────────────

@pytest.mark.parametrize("handler,text", [
    (c.cmd_calculate, "9**9**9"), (c.cmd_calculate, "2 ** 99999999"), (c.cmd_calculate, "(-8) ** 0.5"),
    (c.cmd_calculate, "9 ** 300 * 9 ** 300"), (c.cmd_factorial, "99999999999"),
    (c.cmd_prime_check, "99999999999999999999999"), (c.cmd_power, "9 to the power of 99999999"),
    (c.cmd_roll_dice, "0"), (c.cmd_random_number, "10 1"),
])
def test_awkward_numbers_get_a_quick_short_answer(state, handler, text):
    t = time.monotonic()
    answer = handler(state, text.split())
    assert time.monotonic() - t < 1 and 0 < len(answer) < 120


def test_finding_files(state, tmp_path, monkeypatch):
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    for name, age in (("Downloads/old report.pdf", 900), ("Downloads/New Report.pdf", 10),
                      ("x/node_modules/report.pdf", 1), (".hidden/report.pdf", 1)):
        f = tmp_path / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        os.utime(f, (time.time() - age,) * 2)
    lines = c.cmd_find_file(state, ["report", "*.pdf"]).splitlines()
    assert lines[0].startswith("Found 2 files") and "New Report" in lines[1] and "old" in lines[2]


@pytest.mark.parametrize("exc,says", [
    (requests.exceptions.ConnectionError("HTTPSConnectionPool(host='x', port=443)"), "online"),
    (c.pyperclip.PyperclipException("\n    Pyperclip could not find a copy/paste mechanism"), "clipboard"),
    (PermissionError(13, "Permission denied"), "permission"),
])
def test_errors_are_spoken_in_plain_words(state, dispatcher, exc, says):
    def fail(s, a):
        raise exc
    state.commands["time"].handler = fail
    answer = dispatcher.dispatch("time")
    assert says in answer and "Pool" not in answer and "Errno" not in answer


# ── Startup ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("system", ["linux", "mac", "windows"])
def test_autostart(tmp_path, monkeypatch, system):
    monkeypatch.setattr(startup, "IS_WINDOWS", system == "windows")
    monkeypatch.setattr(startup, "IS_MACOS", system == "mac")
    monkeypatch.setattr(pathlib.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", "")
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    assert "will start" in startup.set_autostart(True)
    f, = [p for p in tmp_path.rglob("*") if p.is_file()]
    text = f.read_text()
    assert "jarvis" in text and sys.executable in text
    if system == "mac":
        import plistlib
        assert plistlib.loads(f.read_bytes())["RunAtLoad"] is True
    assert "no longer" in startup.set_autostart(False)
    assert not f.exists()
    assert "wasn't" in startup.set_autostart(False)


def test_only_one_listens(tmp_path):
    first = startup.claim_single_instance()
    assert first is not None
    code = ("import sys, pathlib, jarvis.storage as s; s.DATA_DIR = pathlib.Path(sys.argv[1]);"
            "import jarvis.startup as u; print('CLAIM', u.claim_single_instance() is not None)")
    from jarvis import storage

    def other():
        return subprocess.run([sys.executable, "-c", code, str(storage.DATA_DIR)], text=True,
                              capture_output=True, cwd=pathlib.Path(__file__).parent.parent).stdout
    assert "CLAIM False" in other()
    first.close()
    assert "CLAIM True" in other()


def test_old_logs_are_removed(tmp_path):
    for name, days in (("jarvis_old.log", 20), ("jarvis_new.log", 1), ("other.log", 99)):
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (time.time() - days * 86400,) * 2)
    startup.remove_old_logs(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["jarvis_new.log", "other.log"]


def test_long_built_in_replies_are_cut_for_speech_only():
    from jarvis.app import MAX_SPOKEN, _short_enough
    assert _short_enough("Short.") == "Short."
    long = _short_enough("\n".join(f"line {i}" for i in range(500)))
    assert len(long) < MAX_SPOKEN + 40 and long.endswith("The rest is on the screen.")
