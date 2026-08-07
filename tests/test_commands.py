"""Regression tests for bugs found and fixed during the package split.

See CHANGELOG.md — both of these existed in the original single-file
script and are unrelated to the restructure itself.
"""
from __future__ import annotations

import datetime

from jarvis.commands import _parse_reminder_time


def test_reminder_time_handles_whisper_mistranscription_with_space():
    # "225 pm" is how Whisper sometimes mis-transcribes "2:25 pm". The
    # original regex used literal control-character bytes instead of \b /
    # \1\2\3, so this silently failed to normalise and usually failed to
    # match at all.
    result = _parse_reminder_time("225 pm")
    assert result is not None
    assert result.hour == 14
    assert result.minute == 25


def test_reminder_time_handles_whisper_mistranscription_no_space():
    result = _parse_reminder_time("225pm")
    assert result is not None
    assert result.hour == 14
    assert result.minute == 25


def test_reminder_time_handles_standard_format():
    result = _parse_reminder_time("3:30 pm")
    assert result is not None
    assert result.hour == 15
    assert result.minute == 30
