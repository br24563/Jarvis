from __future__ import annotations

import pathlib

from jarvis.config import Settings


def test_settings_defaults():
    s = Settings()
    assert s.assistant_name == "Jarvis"
    assert "jarvis" in s.wake_words


def test_settings_roundtrip(tmp_path: pathlib.Path):
    path = tmp_path / "settings.json"
    s = Settings(assistant_name="Friday", tts_voice="en-GB-SoniaNeural")
    s.save(path)

    loaded = Settings.load(path)
    assert loaded.assistant_name == "Friday"
    assert loaded.tts_voice == "en-GB-SoniaNeural"


def test_settings_load_missing_file_returns_defaults(tmp_path: pathlib.Path):
    loaded = Settings.load(tmp_path / "does_not_exist.json")
    assert loaded.assistant_name == "Jarvis"
