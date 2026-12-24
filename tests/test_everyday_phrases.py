"""Everyday wording that has to work even with no AI: spoken durations, the
README's own weather example, and settings that must not outlive one run.
"""
from __future__ import annotations

import json

import pytest

from jarvis.config import Settings
from jarvis.utils import parse_spoken_duration


@pytest.mark.parametrize("text,seconds", [
    ("5 minutes", 300),
    ("for 10 minutes", 600),
    ("for ten minutes", 600),
    ("twenty five minutes", 1500),
    ("twenty-five minutes", 1500),
    ("an hour and a half", 5400),
    ("one and a half hours", 5400),
    ("1.5 hours", 5400),
    ("half an hour", 1800),
    ("a minute and thirty seconds", 90),
    ("1 hour, 30 minutes", 5400),
    ("two hours and five minutes", 7500),
    ("ninety seconds", 90),
    ("a hundred seconds", 100),
    ("10 min", 600),
])
def test_spoken_durations_fully_understood(text, seconds):
    assert parse_spoken_duration(text) == (seconds, True)


@pytest.mark.parametrize("text,seconds", [
    ("10 minutes to check the oven", 600),
    ("ten minutes from now please", 600),
])
def test_leftover_words_are_reported(text, seconds):
    assert parse_spoken_duration(text) == (seconds, False)


@pytest.mark.parametrize("text", ["", "the oven", "ten", "a while"])
def test_no_duration(text):
    assert parse_spoken_duration(text) == (None, False)


@pytest.mark.parametrize("phrase", [
    "set a timer for ten minutes", "set a timer for an hour and a half",
])
def test_timer_accepts_spoken_numbers(dispatcher, state, phrase):
    assert "set for" in dispatcher.dispatch(phrase)
    assert len(state.timers) == 1


@pytest.mark.parametrize("phrase", [
    "what's the weather in Boston", "What’s the weather in Boston?",
    "what is the weather in boston", "weather in Boston", "weather Boston",
])
def test_readme_weather_example_reaches_weather(dispatcher, state, phrase):
    seen = []
    state.commands["weather"].handler = lambda s, args: seen.append(args) or "ok"
    assert dispatcher.dispatch(phrase) == "ok"
    assert seen == [["boston"]]


def test_one_run_flags_are_not_saved(settings, tmp_path):
    settings.text_mode = True
    settings.always_listen = True
    path = tmp_path / "settings.json"
    settings.save(path)
    saved = json.loads(path.read_text())
    assert "text_mode" not in saved and "always_listen" not in saved


def test_one_run_flags_left_by_older_versions_are_ignored(settings, tmp_path):
    path = tmp_path / "settings.json"
    settings.save(path)
    data = json.loads(path.read_text())
    data.update(text_mode=True, always_listen=True, tts_voice="en-GB-RyanNeural")
    path.write_text(json.dumps(data))
    loaded = Settings.load(path)
    assert loaded.text_mode is False and loaded.always_listen is False
    assert loaded.tts_voice == "en-GB-RyanNeural"


def _reminder_time(monkeypatch, now, text):
    """_parse_reminder_time with a fixed clock."""
    import datetime as real
    import types

    import jarvis.commands as commands

    class Clock(real.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(*now)

    monkeypatch.setattr(commands, "datetime",
                        types.SimpleNamespace(datetime=Clock, timedelta=real.timedelta))
    t = commands._parse_reminder_time(text)
    return t and t.strftime("%Y-%m-%d %H:%M")


@pytest.mark.parametrize("now,text,expected", [
    ((2026, 12, 24, 14, 5), "to call mom tomorrow at 9am", "2026-12-25 09:00"),
    ((2026, 12, 24, 8, 0), "to call mom tomorrow at 9am", "2026-12-25 09:00"),
    ((2026, 12, 24, 14, 5), "to call mom at 9am", "2026-12-25 09:00"),
    ((2026, 12, 24, 14, 5), "to call mom at 2027-01-02 09:30", "2027-01-02 09:30"),
])
def test_reminder_day(monkeypatch, now, text, expected):
    assert _reminder_time(monkeypatch, now, text) == expected
