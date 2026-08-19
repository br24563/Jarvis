"""
Integration tests against the REAL openwakeword package — as opposed to
test_wakeword.py, which uses a hand-built stand-in for openwakeword's API.

These are skipped entirely (via importorskip) unless openwakeword is
actually installed, so they're a no-op in the default CI job. A dedicated
`wakeword-integration` CI job installs requirements-wakeword.txt and runs
just this file, so a real mismatch between what jarvis/wakeword.py expects
and the actual installed package's API surface — method names, .predict()
signature, whether .reset() exists at all — is caught in CI instead of
failing silently for a real user (see WakeWordEngine's broad except
Exception, which disables itself quietly on exactly this kind of surprise).
"""
from __future__ import annotations

import numpy as np
import pytest

openwakeword = pytest.importorskip("openwakeword")

from jarvis.wakeword import WakeWordEngine, FRAME_SAMPLES  # noqa: E402


def test_real_openwakeword_loads_hey_jarvis(state):
    engine = WakeWordEngine(state)
    assert engine.available is True, (
        "WakeWordEngine failed to load the real openwakeword package — "
        "likely an API mismatch between jarvis/wakeword.py and the "
        "installed openwakeword version. Check WakeWordEngine.__init__ "
        "against the installed package's actual Model(...) signature."
    )
    assert engine.model_name == "hey_jarvis"


def test_real_openwakeword_predict_on_silence(state):
    engine = WakeWordEngine(state)
    assert engine.available

    silence = np.zeros(FRAME_SAMPLES, dtype="float32")
    score = engine.process_chunk(silence)

    assert isinstance(score, float)
    assert 0.0 <= score <= 1.0, f"unexpected score for silence: {score}"
    # Silence should never register as the wake word.
    assert score < state.settings.wakeword_threshold


def test_real_openwakeword_predict_survives_several_chunks(state):
    """
    Feed a short sequence of chunks (as listen_for_wake_word() would) to
    make sure repeated predict() calls don't raise or otherwise misbehave
    — this is closer to real streaming usage than a single call.
    """
    engine = WakeWordEngine(state)
    assert engine.available

    rng = np.random.default_rng(0)
    for _ in range(10):
        chunk = (rng.standard_normal(FRAME_SAMPLES) * 0.01).astype("float32")
        score = engine.process_chunk(chunk)
        assert isinstance(score, float)
    assert engine.available, "engine disabled itself during normal streaming use"


def test_real_openwakeword_reset_does_not_raise(state):
    engine = WakeWordEngine(state)
    assert engine.available
    engine.reset()  # must not raise, whether or not .reset() truly exists
    # Engine should still be usable afterward.
    score = engine.process_chunk(np.zeros(FRAME_SAMPLES, dtype="float32"))
    assert isinstance(score, float)
