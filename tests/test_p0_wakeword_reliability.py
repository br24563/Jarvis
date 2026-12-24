"""Regression tests for the P0 fixes: no busy-loop on audio-device
failure, and the wake-word loop falling back loudly instead of going
silently unresponsive if the engine dies mid-session.
"""
from __future__ import annotations

import time

from jarvis.stt import STTEngine, AudioDeviceError
from jarvis.wakeword import WakeWordEngine


def test_record_phrase_raises_on_stream_open_failure(state):
    stt = STTEngine.__new__(STTEngine)
    stt.state = state
    stt.cfg = state.settings
    stt._open_stream = lambda: False

    try:
        stt._record_phrase()
        assert False, "expected AudioDeviceError"
    except AudioDeviceError:
        pass


def test_listen_once_propagates_audio_device_error(state):
    stt = STTEngine.__new__(STTEngine)
    stt.state = state
    stt.cfg = state.settings
    stt._calibrated = True
    stt._open_stream = lambda: False
    state.microphone = True

    try:
        stt.listen_once()
        assert False, "expected AudioDeviceError to propagate through listen_once"
    except AudioDeviceError:
        pass


def test_listen_for_wake_word_backs_off_on_stream_failure(state):
    """
    Regression test for a real busy-loop bug: listen_for_wake_word() used
    to return False instantly (no delay at all) when the stream couldn't
    open, so a caller looping on it would pin a CPU core. It must now
    take a meaningful amount of time per call instead.
    """
    stt = STTEngine.__new__(STTEngine)
    stt.state = state
    stt.cfg = state.settings
    stt._open_stream = lambda: False

    engine = WakeWordEngine(state)  # unavailable is fine for this test

    t0 = time.monotonic()
    n = 3
    for _ in range(n):
        detected = stt.listen_for_wake_word(engine)
        assert detected is False
    elapsed = time.monotonic() - t0
    assert elapsed >= n * 0.9, f"busy-loop risk: {n} calls took only {elapsed:.2f}s"


def test_wake_model_loop_falls_back_when_engine_dies_mid_session(state):
    """
    Regression test: if WakeWordEngine.available goes False mid-session
    (an unexpected inference failure), the voice loop must notice and
    switch to text-transcript matching for the rest of the run — not
    silently keep calling listen_for_wake_word() forever while it always
    returns False, which would leave Jarvis unresponsive to the wake word
    with no visible sign anything broke.
    """
    from jarvis.conversation import VoiceLoop

    class FakeEngine:
        available = True

        def reset(self):
            pass

    class FakeSTT:
        by_sound = by_text = 0

        def calibrate(self):
            pass

        def listen_for_wake_word(self, engine, abort=None):
            self.by_sound += 1
            if self.by_sound == 2:
                engine.available = False
            return False

        def listen_once(self, onset_timeout=None, abort=None):
            self.by_text += 1
            state.running = False
            return None

    stt = FakeSTT()
    tts = type("FakeTTS", (), {"busy": False})()
    VoiceLoop(state, stt, tts, FakeEngine(), handle=lambda t: None,
              cancel_request=lambda: None, cancel_pending=lambda: None).run()
    assert stt.by_sound == 2
    assert stt.by_text == 1
