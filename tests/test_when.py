"""Times the way people say them. Now is Thursday 24 December 2026, 14:05."""
from __future__ import annotations

import datetime

import pytest

from jarvis.when import next_time, parse_when

NOW = datetime.datetime(2026, 12, 24, 14, 5)


def show(text, now=NOW):
    w = parse_when(text, now)
    return (w.time and w.time.strftime("%a %d %H:%M"), w.repeat, w.rest)


@pytest.mark.parametrize("text,time,repeat,rest", [
    ("to call mom at 3pm", "Thu 24 15:00", None, "to call mom"),
    ("to call mom at 3", "Thu 24 15:00", None, "to call mom"),
    ("to call mom at 2", "Fri 25 14:00", None, "to call mom"),
    ("to call mom at three pm", "Thu 24 15:00", None, "to call mom"),
    ("to call mom at 225 pm", "Thu 24 14:25", None, "to call mom"),
    ("to call mom at 3 p.m.", "Thu 24 15:00", None, "to call mom"),
    ("to call mom at 9am", "Fri 25 09:00", None, "to call mom"),
    ("to call mom tomorrow at 9", "Fri 25 09:00", None, "to call mom"),
    ("to call mom tomorrow at 3", "Fri 25 15:00", None, "to call mom"),
    ("to call mom tomorrow morning", "Fri 25 09:00", None, "to call mom"),
    ("tomorrow at 9am to call mom", "Fri 25 09:00", None, "to call mom"),
    ("to call mom tonight", "Thu 24 20:00", None, "to call mom"),
    ("to call mom at 9 tonight", "Thu 24 21:00", None, "to call mom"),
    ("to call mom at noon", "Fri 25 12:00", None, "to call mom"),
    ("to call mom on friday at 2pm", "Fri 25 14:00", None, "to call mom"),
    ("to call mom on monday morning", "Mon 28 09:00", None, "to call mom"),
    ("to call mom next thursday at 9am", "Thu 31 09:00", None, "to call mom"),
    ("in 30 minutes to stretch", "Thu 24 14:35", None, "to stretch"),
    ("to stretch in half an hour", "Thu 24 14:35", None, "to stretch"),
    ("to stretch in twenty minutes", "Thu 24 14:25", None, "to stretch"),
    ("to stretch in an hour and a half", "Thu 24 15:35", None, "to stretch"),
    ("to stretch in an hour", "Thu 24 15:05", None, "to stretch"),
    ("every day at 8am to take my pills", "Fri 25 08:00", "daily", "to take my pills"),
    ("to take my pills every day at 8am", "Fri 25 08:00", "daily", "to take my pills"),
    ("to stand up every weekday at 9am", "Fri 25 09:00", "weekdays", "to stand up"),
    ("to put the bins out every tuesday at 7pm", "Tue 29 19:00", "weekly", "to put the bins out"),
    ("to stretch every morning", "Fri 25 09:00", "daily", "to stretch"),
    ("to renew at 2027-01-31 15:00", "Sun 31 15:00", None, "to renew"),
    ("15:30 tea", "Thu 24 15:30", None, "tea"),
])
def test_understood(text, time, repeat, rest):
    assert show(text) == (time, repeat, rest)


@pytest.mark.parametrize("text", [
    "to call mom", "", "at 25:99", "at 13pm", "at 9:75", "2026-99-99 10:00",
    "to put milk in the fridge", "to call mom about the 3 dogs", "to hand in a form",
])
def test_no_time_is_none_not_a_guess_or_a_crash(text):
    assert parse_when(text, NOW).time is None


@pytest.mark.parametrize("repeat,now,expected", [
    ("daily", (2026, 12, 24, 14, 5), "Fri 25 08:00"),
    ("weekdays", (2026, 12, 25, 9, 0), "Mon 28 08:00"),
    ("weekly", (2026, 12, 24, 14, 5), "Thu 31 08:00"),
    ("daily", (2027, 3, 1, 9, 0), "Tue 02 08:00"),       # switched off for months
])
def test_next_repetition(repeat, now, expected):
    first = datetime.datetime(2026, 12, 24, 8, 0)
    assert next_time(first, repeat, datetime.datetime(*now)).strftime("%a %d %H:%M") == expected
