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
