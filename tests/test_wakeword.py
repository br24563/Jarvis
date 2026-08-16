"""Tests for the openwakeword-based wake-word detection feature.

These test the graceful-fallback behavior (openwakeword not installed —
the common case in CI, since it's an optional extra not in
requirements-dev.txt) and, where possible, the detection logic itself
using a lightweight fake in place of the real package.
"""
from __future__ import annotations

import sys
import types

import numpy as np
import pytest

from jarvis.wakeword import WakeWordEngine, _resolve_model_name, BUNDLED_MODEL_ALIASES


# ── Alias resolution (no dependency needed) ────────────────────────────────

def test_resolve_model_name_known_aliases():
    assert _resolve_model_name("jarvis") == "hey_jarvis"
    assert _resolve_model_name("Hey Jarvis") == "hey_jarvis"
    assert _resolve_model_name("alexa") == "alexa"
    assert _resolve_model_name("mycroft") == "hey_mycroft"


def test_resolve_model_name_passthrough_for_unknown():
    assert _resolve_model_name("some_custom_model") == "some_custom_model"


def test_bundled_aliases_cover_default_assistant_name():
    # Settings.assistant_name defaults to "Jarvis" / wake_words include
    # "jarvis" — make sure that maps to a real bundled model name.
    assert BUNDLED_MODEL_ALIASES["jarvis"] == "hey_jarvis"


# ── Graceful fallback when openwakeword isn't installed ────────────────────

def test_engine_unavailable_without_openwakeword(state, monkeypatch):
    import jarvis.wakeword as ww_mod
    monkeypatch.setattr(ww_mod, "_HAS_OPENWAKEWORD", False)
    engine = WakeWordEngine(state)
    assert engine.available is False
    assert engine.model_name is None


def test_engine_unavailable_when_disabled_by_setting(state):
    state.settings.wakeword_model_enabled = False
    engine = WakeWordEngine(state)
    assert engine.available is False


def test_process_chunk_returns_zero_when_unavailable(state, monkeypatch):
    import jarvis.wakeword as ww_mod
    monkeypatch.setattr(ww_mod, "_HAS_OPENWAKEWORD", False)
    engine = WakeWordEngine(state)
    score = engine.process_chunk(np.zeros(1280, dtype="float32"))
    assert score == 0.0


def test_reset_is_a_safe_noop_when_unavailable(state, monkeypatch):
    import jarvis.wakeword as ww_mod
    monkeypatch.setattr(ww_mod, "_HAS_OPENWAKEWORD", False)
    engine = WakeWordEngine(state)
    engine.reset()  # must not raise


# ── Detection logic, using a fake openwakeword module ──────────────────────

@pytest.fixture()
def fake_openwakeword(monkeypatch):
    """
    A minimal fake standing in for the real openwakeword package, just
    exercising the shape of the API this integration relies on
    (Model(wakeword_models=[...]), .predict(frame) -> dict, .reset()).
    """
    module = types.ModuleType("openwakeword")
    module.TRIGGER_SCORE = {"hey_jarvis": 0.0}

    class _Utils:
        @staticmethod
        def download_models(model_list=None):
            pass

    class _Model:
        def __init__(self, wakeword_models=None, inference_framework="onnx"):
            self.wakeword_models = wakeword_models or []
            self.reset_count = 0

        def predict(self, frame):
            return dict(module.TRIGGER_SCORE)

        def reset(self):
            self.reset_count += 1

    module.utils = _Utils
    module.Model = _Model

    monkeypatch.setitem(sys.modules, "openwakeword", module)
    import jarvis.wakeword as ww_mod
    monkeypatch.setattr(ww_mod, "openwakeword_mod", module)
    monkeypatch.setattr(ww_mod, "_HAS_OPENWAKEWORD", True)
    return module


def test_engine_loads_with_fake_openwakeword(state, fake_openwakeword):
    engine = WakeWordEngine(state)
    assert engine.available is True
    assert engine.model_name == "hey_jarvis"


def test_process_chunk_below_threshold(state, fake_openwakeword):
    fake_openwakeword.TRIGGER_SCORE = {"hey_jarvis": 0.02}
    engine = WakeWordEngine(state)
    score = engine.process_chunk(np.zeros(1280, dtype="float32"))
    assert score < state.settings.wakeword_threshold


def test_process_chunk_above_threshold(state, fake_openwakeword):
    fake_openwakeword.TRIGGER_SCORE = {"hey_jarvis": 0.95}
    engine = WakeWordEngine(state)
    score = engine.process_chunk(np.zeros(1280, dtype="float32"))
    assert score >= state.settings.wakeword_threshold


def test_reset_calls_underlying_model_reset(state, fake_openwakeword):
    engine = WakeWordEngine(state)
    engine.reset()
    assert engine._model.reset_count == 1


def test_listen_for_wake_word_triggers_on_threshold(state, fake_openwakeword):
    from jarvis.stt import STTEngine

    fake_openwakeword.TRIGGER_SCORE = {"hey_jarvis": 0.01}
    calls = {"n": 0}

    class FakeStream:
        def read(self, n):
            calls["n"] += 1
            if calls["n"] >= 5:
                fake_openwakeword.TRIGGER_SCORE = {"hey_jarvis": 0.9}
            return np.zeros(n, dtype="float32"), False

    stt = STTEngine.__new__(STTEngine)
    stt.state = state
    stt.cfg = state.settings
    stt._stream = FakeStream()
    stt._open_stream = lambda: True

    engine = WakeWordEngine(state)
    detected = stt.listen_for_wake_word(engine)
    assert detected is True
    assert calls["n"] == 5


def test_listen_for_wake_word_exits_cleanly_on_shutdown(state, fake_openwakeword):
    from jarvis.stt import STTEngine

    fake_openwakeword.TRIGGER_SCORE = {"hey_jarvis": 0.01}

    class FakeStream:
        def read(self, n):
            return np.zeros(n, dtype="float32"), False

    stt = STTEngine.__new__(STTEngine)
    stt.state = state
    stt.cfg = state.settings
    stt._stream = FakeStream()
    stt._open_stream = lambda: True

    state.running = False
    engine = WakeWordEngine(state)
    detected = stt.listen_for_wake_word(engine)
    assert detected is False
