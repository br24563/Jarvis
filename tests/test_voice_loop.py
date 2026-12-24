"""Turn-taking: wake word, follow-ups, interruptions. The microphone, the
speaker and the clock are fakes; the loop and the interrupt detection are real.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

import jarvis.conversation as conversation
from jarvis.conversation import ANSWER_WINDOW, VoiceLoop
from jarvis.stt import AudioDeviceError, STTEngine, classify_interrupt

WAKE = ("jarvis", "hey jarvis", "ok jarvis")


# ── What counts as cutting in ────────────────────────────────────────────────

@pytest.mark.parametrize("heard,saying,expected", [
    ("Stop.", "It is sunny.", "stop"),
    ("okay stop please", "It is sunny.", "stop"),
    ("Jarvis, stop!", "It is sunny.", "stop"),
    ("Never mind.", "It is sunny.", "stop"),
    ("Jarvis", "It is sunny.", "wake"),
    ("Hey Jarvis, what about", "It is sunny.", "wake"),
    ("The next stop is Paris.", "The next stop is Paris.", None),
    ("I'm Jarvis", "Hello! I'm Jarvis. How can I help?", None),
    ("Paris is the capital", "Something else entirely", None),
    ("it is sunny", "It is sunny.", None),
    ("nonstop flights", "Two flights.", None),
    ("", "", None),
])
def test_classify_interrupt(heard, saying, expected):
    assert classify_interrupt(heard, saying, WAKE) == expected


# ── The loop ─────────────────────────────────────────────────────────────────

class FakeTTS:
    def __init__(self):
        self.busy, self.now_saying = False, ""
        self.said, self.interrupted = [], 0

    def speak(self, text):
        self.said.append(text)

    def interrupt(self):
        self.interrupted += 1
        self.busy = False


class FakeSTT:
    """Each call takes the next scripted (method, result) step."""

    def __init__(self, state, script):
        self.state, self.script, self.calls = state, list(script), []

    def _next(self, method, **info):
        if not self.script:
            self.state.running = False
            return None
        expected, result = self.script.pop(0)
        self.calls.append((method, info))
        assert method == expected, f"loop did {method}, test expected {expected}"
        if isinstance(result, Exception):
            raise result
        return result() if callable(result) else result

    def calibrate(self):
        self.calls.append(("calibrate", {}))

    def reconnect(self):
        self.calls.append(("reconnect", {}))

    def settle(self):
        self.calls.append(("settle", {}))

    def listen_once(self, onset_timeout=None, abort=None):
        return self._next("listen", window=onset_timeout)

    def listen_for_wake_word(self, engine, abort=None):
        return self._next("wake_sound") or False

    def listen_for_interrupt(self, is_busy, now_saying, engine=None):
        if self.script and self.script[0][0] == "busy":
            return self._next("busy")
        deadline = time.monotonic() + 5
        while is_busy():
            assert time.monotonic() < deadline, "never stopped being busy"
            time.sleep(0.002)
        return None

    contains_wake_word = STTEngine.contains_wake_word
    _WAKE_MISHEARS = STTEngine._WAKE_MISHEARS

    @property
    def cfg(self):
        return self.state.settings


class Engine:
    available = True

    def reset(self):
        pass


@pytest.fixture()
def loop(state, monkeypatch):
    monkeypatch.setattr(conversation.time, "sleep", lambda s: None)

    def make(script, engine=None, reply=None):
        stt, tts = FakeSTT(state, script), FakeTTS()
        log = {"asked": [], "cancelled": 0, "pending_dropped": 0}

        def handle(text):
            state.conversation_over = False
            log["asked"].append(text)
            if reply:
                reply(text, tts)

        def cancel():
            log["cancelled"] += 1

        def cancel_pending():
            log["pending_dropped"] += 1
            state.pending_confirmation = state.pending_clarification = None

        v = VoiceLoop(state, stt, tts, engine, handle, cancel, cancel_pending)
        t = threading.Thread(target=v.run, daemon=True)
        t.start()
        t.join(10)
        assert not t.is_alive()
        log.update(stt=stt, tts=tts, windows=[i["window"] for m, i in stt.calls if m == "listen"])
        return log
    return make


def test_follow_up_needs_no_wake_word(loop):
    r = loop([("listen", "Jarvis, what's the weather"), ("listen", "and tomorrow")])
    assert r["asked"] == ["what's the weather", "and tomorrow"]
    assert r["windows"] == [None, 8.0]
    assert [m for m, _ in r["stt"].calls][1:4] == ["listen", "settle", "listen"], \
        "Jarvis's own last words must not be heard as the follow-up"


def test_silence_goes_back_to_the_wake_word(loop):
    r = loop([("listen", "Jarvis what time is it"), ("listen", None),
              ("listen", "nice weather today")])
    assert r["asked"] == ["what time is it"]
    assert r["windows"] == [None, 8.0, None]


def test_follow_up_can_be_turned_off(loop, state):
    state.settings.follow_up_seconds = 0
    r = loop([("listen", "Jarvis what time is it"), ("listen", "and the date")])
    assert r["asked"] == ["what time is it"]


def test_conversation_over_goes_back_to_the_wake_word(loop, state):
    def reply(text, tts):
        state.conversation_over = True
    r = loop([("listen", "Jarvis thanks"), ("listen", "so as I was saying")], reply=reply)
    assert r["asked"] == ["thanks"]


@pytest.mark.parametrize("follow_up", [8.0, 0])
def test_a_question_gets_a_longer_window_then_expires(loop, state, follow_up):
    state.settings.follow_up_seconds = follow_up

    def reply(text, tts):
        state.pending_confirmation = (state.commands["shutdown"], [])
    r = loop([("listen", "Jarvis shut down"), ("listen", None), ("listen", "yes")], reply=reply)
    assert r["windows"] == [None, ANSWER_WINDOW, None]
    assert r["asked"] == ["shut down"]
    assert r["pending_dropped"] >= 1 and state.pending_confirmation is None


def test_stop_silences_without_a_new_request(loop):
    def reply(text, tts):
        tts.busy = True
    r = loop([("listen", "Jarvis tell me a story"), ("busy", "stop"),
              ("listen", "somebody else talking")], reply=reply)
    assert r["tts"].interrupted == 1 and r["cancelled"] == 1 and r["pending_dropped"] == 1
    assert r["asked"] == ["tell me a story"]
    assert r["windows"] == [None, None]


def test_wake_word_silences_and_listens(loop):
    def reply(text, tts):
        tts.busy = len(text) > 10
    r = loop([("listen", "Jarvis tell me a story"), ("busy", "wake"),
              ("listen", "a joke")], reply=reply)
    assert r["asked"] == ["tell me a story", "a joke"]
    assert r["tts"].interrupted == 1
    assert "Yes?" not in r["tts"].said


def test_stop_works_while_still_thinking(loop):
    """The old request may hang on the network; the loop must move on."""
    release = threading.Event()

    def reply(text, tts):
        if "story" in text:
            release.wait(5)
    r = loop([("listen", "Jarvis tell me a story"), ("busy", "stop"),
              ("listen", "Jarvis time")], reply=reply)
    release.set()
    assert r["asked"] == ["tell me a story", "time"]


def test_an_alert_can_be_stopped_while_waiting(loop, state):
    holder = {}

    def alert():
        holder["tts"].busy = True
        return None
    stt_script = [("listen", alert), ("busy", "stop"), ("listen", None)]
    real = VoiceLoop.__init__

    def init(self, st, stt, tts, *a, **k):
        holder["tts"] = tts
        real(self, st, stt, tts, *a, **k)
    VoiceLoop.__init__ = init
    try:
        r = loop(stt_script)
    finally:
        VoiceLoop.__init__ = real
    assert r["tts"].interrupted == 1 and r["asked"] == []


def test_wake_sound_then_command_in_one_breath(loop):
    r = loop([("wake_sound", True), ("listen", "what's the weather")], engine=Engine())
    assert r["asked"] == ["what's the weather"]
    assert r["tts"].said == []


@pytest.mark.parametrize("first", [None, "Jarvis.", "Travis"])
def test_wake_sound_alone_prompts(loop, first):
    r = loop([("wake_sound", True), ("listen", first), ("listen", "what time is it")],
             engine=Engine())
    assert r["tts"].said == ["Yes?"]
    assert r["asked"] == ["what time is it"]


def test_tail_of_the_wake_word_is_removed(loop):
    r = loop([("wake_sound", True), ("listen", "Jarvis, what time is it?")], engine=Engine())
    assert r["asked"] == ["what time is it"]


def test_always_listen_uses_no_wake_word(loop, state):
    state.settings.always_listen = True
    r = loop([("listen", "what time is it"), ("listen", "and the date")])
    assert r["asked"] == ["what time is it", "and the date"]


def test_noise_is_measured_before_anyone_is_asked_to_speak(loop):
    r = loop([("listen", None)])
    assert [m for m, _ in r["stt"].calls][0] == "calibrate"


def test_a_lost_microphone_is_announced_once_and_recovers(loop):
    r = loop([("listen", AudioDeviceError("gone"))] * 40 + [("listen", "Jarvis time")])
    assert r["tts"].said == ["I've lost the microphone. I'll keep looking for it.",
                             "I can hear you again."]
    assert [m for m, _ in r["stt"].calls].count("reconnect") == 36
    assert r["asked"] == ["time"]


def test_a_single_hiccup_is_not_mentioned(loop):
    r = loop([("listen", AudioDeviceError("blip")), ("listen", "Jarvis time")])
    assert r["tts"].said == [] and r["asked"] == ["time"]


# ── Real capture code on a fake audio stream ─────────────────────────────────

LOUD, QUIET = 0.2, 0.0


class Stream:
    """levels: loudness of successive 0.1 s of audio; silence afterwards."""

    def __init__(self, levels):
        self.levels, self.reads = list(levels), 0

    def read(self, n):
        self.reads += 1
        assert self.reads < 2000, "listened forever"
        level = self.levels.pop(0) if self.levels else QUIET
        return np.full((n, 1), level, dtype="float32"), False


@pytest.fixture()
def stt(state):
    def make(levels, transcripts=()):
        s = STTEngine.__new__(STTEngine)
        s.state, s.cfg = state, state.settings
        s._stream, s._open_stream = Stream(levels), lambda: True
        s._noise_level, s._chunk_size, s._calibrated = 0.05, 1600, True
        state.microphone = True
        s.heard, s.lengths = list(transcripts), []

        def transcribe(audio):
            s.lengths.append(len(audio) / 16000)
            return s.heard.pop(0) if s.heard else ""
        s._transcribe = transcribe
        return s
    return make


def test_gives_up_when_nobody_speaks(stt):
    s = stt([])
    assert s.listen_once(onset_timeout=1.0) is None
    assert s._stream.reads == 10


def test_window_limits_the_start_not_the_length(stt):
    s = stt([QUIET] * 5 + [LOUD] * 40, ["a long sentence"])
    assert s.listen_once(onset_timeout=1.0) == "a long sentence"
    assert s.lengths[0] > 4.0


def test_keeps_the_soft_start_of_a_sentence(stt):
    s = stt([QUIET] * 5 + [0.04, LOUD, LOUD], ["hi"])
    audio = s._record_phrase()
    assert np.isclose(audio, 0.04).any()


def test_silence_can_be_abandoned_but_speech_is_not(stt):
    assert stt([]).listen_once(abort=lambda: True) is None
    s = stt([LOUD] * 5, ["hello there"])
    calls = iter([False] + [True] * 100)
    assert s.listen_once(abort=lambda: next(calls)) == "hello there"


def busy_for(stt_engine, reads):
    return lambda: stt_engine._stream.reads < reads


def test_hears_stop(stt):
    s = stt([QUIET, LOUD, LOUD, LOUD], ["Stop."])
    assert s.listen_for_interrupt(busy_for(s, 200), lambda: "It is sunny.") == "stop"
    assert s._stream.reads < 15


def test_hears_stop_through_its_own_voice(stt):
    s = stt([LOUD] * 200, ["it is sunny today and", "warm stop tomorrow"])
    saying = lambda: "It is sunny today and warm tomorrow."
    assert s.listen_for_interrupt(busy_for(s, 200), saying) == "stop"


def test_does_not_interrupt_itself(stt):
    s = stt([LOUD] * 60, ["the next stop", "I'm Jarvis"] * 5)
    saying = lambda: "The next stop is home. I'm Jarvis."
    assert s.listen_for_interrupt(busy_for(s, 60), saying) is None


def test_echo_of_the_previous_sentence_does_not_count(stt):
    """What was heard may be the end of a sentence that has just finished."""
    s = stt([LOUD] * 6 + [QUIET] * 10, ["the bus stop"])
    saying = lambda: "Go to the bus stop." if s._stream.reads < 4 else "Then turn left."
    assert s.listen_for_interrupt(busy_for(s, 30), saying) is None


def test_a_knock_is_not_transcribed(stt):
    s = stt([LOUD] + [QUIET] * 20, ["stop"])
    assert s.listen_for_interrupt(busy_for(s, 30), lambda: "") is None
    assert s.lengths == []


def test_hears_the_wake_word_by_sound(stt):
    s = stt([QUIET] * 100)

    class Model(Engine):
        def process_chunk(self, chunk):
            return 0.9 if s._stream.reads == 5 else 0.0
    assert s.listen_for_interrupt(busy_for(s, 100), lambda: "Sunny.", Model()) == "wake"
    Model.process_chunk = lambda self, chunk: 0.9
    assert s.listen_for_interrupt(busy_for(s, 100), lambda: "I'm Jarvis.", Model()) is None


def test_broken_stream_while_busy_raises(stt):
    s = stt([])

    def read(n):
        raise RuntimeError("unplugged")
    s._stream.read = read
    with pytest.raises(AudioDeviceError):
        s.listen_for_interrupt(lambda: True, lambda: "")
