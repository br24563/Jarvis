from __future__ import annotations

from jarvis.utils import _bytes_to_human, _duration_to_seconds


def test_bytes_to_human():
    assert _bytes_to_human(500) == "500.0 B"
    assert _bytes_to_human(2048) == "2.0 KB"
    assert _bytes_to_human(5 * 1024 * 1024) == "5.0 MB"


def test_duration_to_seconds_minutes():
    assert _duration_to_seconds("5 minutes") == 300


def test_duration_to_seconds_combined():
    assert _duration_to_seconds("1 hour 30 minutes") == 5400


def test_duration_to_seconds_seconds_only():
    assert _duration_to_seconds("45 seconds") == 45


def test_duration_to_seconds_no_match_returns_none():
    assert _duration_to_seconds("not a duration") is None
