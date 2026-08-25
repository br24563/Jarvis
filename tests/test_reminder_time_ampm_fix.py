"""Regression test for a pre-existing bug in _parse_reminder_time, found
while building the clarification-flow feature: "3pm" (no minutes) parsed
as 3:00 AM instead of PM, because the am/pm capture group was assumed to
always sit at index 3, which is only true for the pattern that also
captures minutes.
"""
from __future__ import annotations

from jarvis.commands import _parse_reminder_time


def test_bare_hour_pm_parses_correctly():
    result = _parse_reminder_time("3pm")
    assert result.hour == 15
    assert result.minute == 0


def test_bare_hour_am_parses_correctly():
    result = _parse_reminder_time("9am")
    assert result.hour == 9
    assert result.minute == 0


def test_noon_edge_case():
    result = _parse_reminder_time("12pm")
    assert result.hour == 12


def test_midnight_edge_case():
    result = _parse_reminder_time("12am")
    assert result.hour == 0


def test_hour_and_minutes_still_works():
    # This case already worked before the fix — guards against a
    # regression in the other direction.
    result = _parse_reminder_time("3:30pm")
    assert result.hour == 15
    assert result.minute == 30
