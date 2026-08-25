"""Tests for the ClarificationNeeded follow-up-question mechanism, and its
first real use in cmd_reminder_set (asking "what time?" instead of just
failing when no time can be parsed).
"""
from __future__ import annotations

import pathlib
import tempfile

from jarvis.commands import _get_reminders


def _isolate_reminders(monkeypatch, tmp_path):
    import jarvis.commands as cmds
    monkeypatch.setattr(cmds, "_REMINDERS_FILE", tmp_path / "reminders.json")


def test_reminder_without_time_asks_for_clarification(state, dispatcher, monkeypatch, tmp_path):
    _isolate_reminders(monkeypatch, tmp_path)
    response = dispatcher.dispatch("remind me to call mom")
    assert "what time" in response.lower()
    assert state.pending_clarification is not None


def test_reminder_clarification_resume_completes_correctly(state, dispatcher, monkeypatch, tmp_path):
    _isolate_reminders(monkeypatch, tmp_path)
    dispatcher.dispatch("remind me to call mom")
    response = dispatcher.dispatch("3pm")
    assert "Reminder #1 set" in response
    assert "03:00 PM" in response  # regression check for the am/pm bug fix
    reminders = _get_reminders(state)
    assert len(reminders) == 1
    # Message must be exactly "call mom" — not polluted with "3pm" from a
    # naive concatenate-and-re-parse approach.
    assert reminders[0]["message"] == "call mom"
    assert state.pending_clarification is None


def test_bare_remind_me_falls_back_to_generic_message(state, dispatcher, monkeypatch, tmp_path):
    _isolate_reminders(monkeypatch, tmp_path)
    dispatcher.dispatch("remind me")
    response = dispatcher.dispatch("in 10 minutes")
    assert "Reminder #1 set" in response
    reminders = _get_reminders(state)
    assert reminders[0]["message"] == "your reminder"


def test_unparseable_clarification_answer_gives_up_gracefully(state, dispatcher, monkeypatch, tmp_path):
    _isolate_reminders(monkeypatch, tmp_path)
    dispatcher.dispatch("remind me to water the plants")
    response = dispatcher.dispatch("blah blah nonsense")
    assert "still couldn't parse" in response.lower()
    assert state.pending_clarification is None
    assert len(_get_reminders(state)) == 0


def test_unrelated_commands_unaffected_by_clarification_mechanism(dispatcher):
    response = dispatcher.dispatch("what time is it")
    assert "time is" in response.lower()
