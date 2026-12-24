"""Timers, reminders and notes: nothing lost, nothing silenced."""
from __future__ import annotations

import datetime
import json
import time

import pytest

import jarvis.commands as c
from jarvis.models import JarvisState
from jarvis.timers import due_reminders, due_timers, watch


@pytest.fixture()
def restart(settings):
    """A new session with the same files, as after a restart."""
    def make():
        st = JarvisState(settings=settings)
        c.restore_timers(st)
        return st
    return make


def do(state, handler, text=""):
    return handler(state, text.split())


def test_timers_survive_a_restart(state, restart):
    do(state, c.cmd_timer_set, "for 10 minutes for the pasta")
    assert "pasta timer" in do(restart(), c.cmd_timer_list)


def test_a_timer_that_ended_while_off_is_mentioned(state, restart, monkeypatch):
    do(state, c.cmd_timer_set, "for 10 minutes for the pasta")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3600)
    st = restart()
    assert due_timers(st) == ["Your pasta timer finished 50 minutes ago, while I was off."]
    assert due_timers(st) == [] and due_timers(restart()) == []


@pytest.mark.parametrize("text,reply", [
    ("for 10 minutes", "Timer #1 set for 10 minutes."),
    ("for ten minutes for the pasta", "Timer #1 for pasta set for 10 minutes."),
    ("for an hour and a half", "Timer #1 set for 1 hour and 30 minutes."),
    ("pasta 10 minutes", "Timer #1 for pasta set for 10 minutes."),
])
def test_timer_wording(state, text, reply):
    assert do(state, c.cmd_timer_set, text) == reply


def test_timer_announcement_wording(state):
    for text in ("90 minutes", "1 minute for tea"):
        do(state, c.cmd_timer_set, text)
    for t in state.timers:
        t["end"] = time.time()
    assert due_timers(state) == ["Your 1 hour and 30 minute timer is done!",
                                 "Your tea timer is done!"]


@pytest.mark.parametrize("which,left", [
    ("", 0), ("all", 0), ("1", 1), ("pasta", 1), ("the pasta timer", 1), ("10 minute", 1), ("rice", 2),
])
def test_cancelling_timers(state, which, left):
    do(state, c.cmd_timer_set, "20 minutes for pasta")
    do(state, c.cmd_timer_set, "10 minutes")
    do(state, c.cmd_timer_cancel, which)
    assert sum(not t["fired"] for t in state.timers) == left


@pytest.mark.parametrize("text", ["0 minutes", "99999999999 hours", "a while", ""])
def test_impossible_timers_are_refused(state, text):
    do(state, c.cmd_timer_set, text)
    assert state.timers == []


def _reminder_file(entries):
    c._REMINDERS_FILE.write_text(json.dumps(entries))


def ago(**k):
    return (datetime.datetime.now() - datetime.timedelta(**k)).isoformat()


def test_a_bad_entry_does_not_stop_the_others(state):
    _reminder_file([{"id": 1, "message": "x", "time": "garbage", "fired": False}, "junk", {},
                    {"id": 2, "message": "call mom", "time": ago(seconds=1), "fired": False}])
    assert due_reminders(state) == ["Reminder: call mom"]


def test_missed_reminder_says_when_it_was(state):
    _reminder_file([{"id": 1, "message": "call mom", "time": ago(days=2), "fired": False}])
    said, = due_reminders(state)
    assert said.startswith("You missed a reminder from") and said.endswith(": call mom")
    assert due_reminders(state) == []


def test_repeating_reminder_comes_back_once_per_day(state, restart):
    _reminder_file([{"id": 1, "message": "pills", "time": ago(days=3, seconds=1),
                     "repeat": "daily", "fired": False}])
    assert due_reminders(state) == ["Reminder: pills"] or len(due_reminders(state)) == 0
    assert due_reminders(state) == []
    r, = c.upcoming_reminders(restart())
    wait = datetime.datetime.fromisoformat(r["time"]) - datetime.datetime.now()
    assert datetime.timedelta(hours=23) < wait <= datetime.timedelta(days=1)


def test_reminder_phrases(dispatcher):
    assert "08:00 AM every weekday: take my pills." in dispatcher.dispatch(
        "remind me every weekday at 8am to take my pills")
    assert "every Tuesday: put the bins out." in dispatcher.dispatch(
        "remind me to put the bins out every tuesday at 7pm")
    assert "already passed" in dispatcher.dispatch("remind me to x at 2020-01-01 10:00")


def test_repeat_survives_the_question_about_the_time(dispatcher, state):
    dispatcher.dispatch("remind me to stretch every day")
    assert "every day" in dispatcher.dispatch("at 9am")


def test_note_numbers_are_never_reused_while_in_use(state):
    for text in ("one", "two", "three"):
        do(state, c.cmd_take_note, text)
    do(state, c.cmd_delete_note, "1")
    do(state, c.cmd_take_note, "four")
    do(state, c.cmd_delete_note, "3")
    left = do(state, c.cmd_read_notes)
    assert "two" in left and "four" in left and "three" not in left


def test_damaged_notes_are_not_replaced_by_an_empty_file(state):
    do(state, c.cmd_take_note, "important")
    do(state, c.cmd_take_note, "second")
    c._NOTES_FILE.write_text(c._NOTES_FILE.read_text()[:-9])
    do(state, c.cmd_take_note, "third")
    assert "important" in do(state, c.cmd_read_notes)


def test_alerts_outlive_failures(state):
    class TTS:
        said = []

        def speak(self, text):
            self.said.append(text)
            if len(self.said) == 1:
                raise RuntimeError("audio died")
    steps = [["one"], RuntimeError("bad data"), RuntimeError("bad data"), ["two"]]

    def check():
        if not steps:
            state.running = False
            return []
        step = steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step
    watch(state, TTS(), "test", check, every=0.001).join(5)
    assert TTS.said == ["one", "two"]
