"""Speaking while the answer is still being written, and being cut off."""
from __future__ import annotations

import threading
import time

import pytest

from jarvis.speech import SentenceBuffer, SpeechStream, clean_for_speech
from jarvis.tts import TTSEngine


def split(*pieces):
    buf, out = SentenceBuffer(), []
    for p in pieces:
        out += buf.feed(p)
    return out + buf.flush()


@pytest.mark.parametrize("pieces,expected", [
    (["It is 3.5 degrees. Dr. Smith agrees."], ["It is 3.5 degrees.", "Dr. Smith agrees."]),
    (["Hel", "lo th", "ere. How", " are you?"], ["Hello there.", "How are you?"]),
    (["At 3 p.m. today you have one meeting."], ["At 3 p.m. today you have one meeting."]),
    (["First line\nSecond line"], ["First line", "Second line"]),
    (["No full stop"], ["No full stop"]),
    (["Really?! Yes."], ["Really?!", "Yes."]),
    (['He said "stop." Then left.'], ['He said "stop."', "Then left."]),
    (["Opening example.com now."], ["Opening example.com now."]),
    (["   \n  "], []),
])
def test_sentences(pieces, expected):
    assert split(*pieces) == expected


def test_a_sentence_is_ready_before_the_next_one_ends():
    buf = SentenceBuffer()
    assert buf.feed("It's sunny. And") == ["It's sunny."]


def test_very_long_sentence_is_broken_at_a_comma():
    parts = split("word " * 60 + "end, " + "word " * 60 + "end.")
    assert len(parts) >= 2 and all(len(p) < 400 for p in parts)


@pytest.mark.parametrize("raw,spoken", [
    ("**Bold** and *soft* and `code`", "Bold and soft and code"),
    ("## Heading", "Heading"),
    ("- item one", "item one"),
    ("See [the docs](https://example.com/a?b=c).", "See the docs."),
    ("Go to https://example.com/long/path now", "Go to the link now"),
    ("2 * 3 is 6", "2 * 3 is 6"),
    ("snake_case stays", "snake_case stays"),
    ("Done ✅", "Done"),
])
def test_only_words_are_spoken(raw, spoken):
    assert clean_for_speech(raw) == spoken


class FakeTTS(TTSEngine):
    """The real engine with synthesis and the speaker replaced."""

    def __init__(self, state, synth_time=0.0, play_time=0.0):
        self.synth_time, self.play_time = synth_time, play_time
        self.played, self.fail_on = [], set()
        self.started = threading.Event()
        self._setup(state)

    async def _synthesize(self, text, out_path):
        time.sleep(self.synth_time)
        if text in self.fail_on:
            raise RuntimeError("no voice")
        out_path.write_text(text)

    def _start_playback(self, path):
        self.played.append(path.read_text())
        self._until = time.monotonic() + self.play_time
        self.started.set()

    def _playing(self):
        return time.monotonic() < self._until

    def _stop_playback(self):
        self._until = 0


@pytest.fixture()
def tts(state):
    return FakeTTS(state)


def test_first_sentence_plays_before_the_answer_is_finished(tts):
    s = SpeechStream(tts)
    s.feed("It's sunny. ")
    assert tts.started.wait(2)
    assert tts.played == ["It's sunny."]
    s.feed("Take a hat.")
    s.finish()
    s.wait(2)
    assert tts.played == ["It's sunny.", "Take a hat."]


def test_order_is_kept_and_the_next_sentence_is_prepared_early(state):
    tts = FakeTTS(state, synth_time=0.1, play_time=0.1)
    s = SpeechStream(tts)
    t0 = time.monotonic()
    s.feed("One. Two. Three. Four.")
    s.finish()
    s.wait(5)
    assert tts.played == ["One.", "Two.", "Three.", "Four."]
    assert time.monotonic() - t0 < 0.75, "preparing and playing should overlap"


def test_interrupt_stops_now_and_drops_the_rest(state):
    tts = FakeTTS(state, play_time=5)
    s = SpeechStream(tts)
    s.feed("One. Two. Three.")
    assert tts.started.wait(2)
    assert tts.busy and tts.now_saying == "One."
    t0 = time.monotonic()
    tts.interrupt()
    s.feed("Four.")
    s.finish()
    s.wait(2)
    assert time.monotonic() - t0 < 0.5
    assert tts.played == ["One."]
    assert not tts.busy


def test_interrupt_reaches_plain_speak_too(state):
    tts = FakeTTS(state, play_time=5)
    t = tts.speak_async("Reminder: call mom")
    assert tts.started.wait(2)
    tts.interrupt()
    t.join(1)
    assert not t.is_alive()


def test_speech_after_an_interrupt_works(state):
    tts = FakeTTS(state)
    tts.interrupt()
    tts.speak("Hello.")
    s = SpeechStream(tts)
    s.feed("Again.")
    s.finish()
    s.wait(2)
    assert tts.played == ["Hello.", "Again."]


def test_one_failed_sentence_does_not_silence_the_rest(tts):
    tts.fail_on = {"Two."}
    s = SpeechStream(tts)
    s.feed("One. Two. Three.")
    s.finish()
    s.wait(2)
    assert tts.played == ["One.", "Three."]
    assert not tts.busy


def test_muted_says_nothing(tts, state):
    state.muted = True
    s = SpeechStream(tts)
    s.feed("One. Two.")
    s.finish()
    s.wait(2)
    tts.speak("Three.")
    assert tts.played == [] and not tts.busy


def test_busy_covers_the_gap_between_sentences(tts):
    s = SpeechStream(tts)
    s.feed("One. ")
    time.sleep(0.15)
    assert tts.busy, "more is coming, so Jarvis still has the floor"
    s.finish()
    s.wait(2)
    assert not tts.busy


def test_answers_do_not_pile_up_on_disk(tts, state):
    s = SpeechStream(tts)
    s.feed("Something said only once.")
    s.finish()
    s.wait(2)
    assert list(state.settings.tts_cache_dir.glob("*.mp3")) == []
    assert list(state.settings.cache_dir.glob("*.mp3")) == []


def test_missing_audio_does_not_hang(tts):
    def broken(path):
        raise RuntimeError("no device")
    tts._start_playback = broken
    tts.speak("Hello.")
    assert not tts.busy
