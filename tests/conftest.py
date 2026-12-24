"""Shared pytest fixtures.

Note: these tests exercise command registration and dispatch, which don't
require a microphone or audio output device — TTSEngine / STTEngine are
never instantiated here, so the suite runs fine in a headless CI runner.
"""
from __future__ import annotations

import pathlib

import pytest

from jarvis.config import Settings
from jarvis.models import JarvisState
from jarvis.registry import register_all_commands
from jarvis.dispatcher import Dispatcher


@pytest.fixture(autouse=True)
def _isolated_user_files(tmp_path_factory, monkeypatch):
    """
    Keep tests away from the real ~/.jarvis. Without this, running the suite
    left 100 "task N" reminders in the developer's own reminders file, for
    Jarvis to read out later (and the test that did it failed on a second run).
    """
    import jarvis.commands as commands
    import jarvis.storage as storage

    home = tmp_path_factory.mktemp("jarvis_home")
    monkeypatch.setattr(storage, "DATA_DIR", home)
    storage.take_problems()
    for name in ("_REMINDERS_FILE", "_NOTES_FILE", "_TIMERS_FILE"):
        monkeypatch.setattr(commands, name, home / getattr(commands, name).name)
    import jarvis.local_voice as local_voice
    monkeypatch.setattr(local_voice, "available", lambda: False)
    # No test may use real credentials or reach the real AI service.
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE",
                "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(home / "anthropic"))


@pytest.fixture()
def settings(tmp_path: pathlib.Path) -> Settings:
    return Settings(
        cache_dir=tmp_path / "cache",
        tts_cache_dir=tmp_path / "tts_cache",
    )


@pytest.fixture()
def state(settings: Settings) -> JarvisState:
    st = JarvisState(settings=settings)
    register_all_commands(st)
    return st


@pytest.fixture()
def dispatcher(state: JarvisState) -> Dispatcher:
    d = Dispatcher(state)
    d.rebuild_indexes()
    return d
