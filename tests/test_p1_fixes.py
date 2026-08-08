"""Regression tests for the P1 fixes: stable TTS cache keys, LRU disk-cache
eviction, and thread-safe timers/reminders.
"""
from __future__ import annotations

import os
import subprocess
import sys
import pathlib
import threading
import time

from jarvis.tts import _tts_cache_key, TTSEngine
from jarvis.commands import (
    cmd_reminder_set,
    cmd_timer_set,
    _get_reminders,
    _put_reminders,
)


def test_tts_cache_key_deterministic_within_process():
    a = _tts_cache_key("Hello! How can I help you?")
    b = _tts_cache_key("Hello! How can I help you?")
    assert a == b


def test_tts_cache_key_stable_across_hash_seeds():
    """
    The original bug: TTSEngine._cache_path() used the builtin hash(),
    which Python randomizes per-process (PYTHONHASHSEED) by default, so
    the same phrase produced a different cache filename every run — the
    disk cache never actually hit across restarts. This proves the fix
    (hashlib.sha256) is seed-independent by running in fresh subprocesses
    with different explicit seeds.
    """
    repo_root = str(pathlib.Path(__file__).resolve().parents[1])
    script = (
        "from jarvis.tts import _tts_cache_key; "
        "print(_tts_cache_key('Hello! How can I help you?'))"
    )
    results = set()
    for seed in ("0", "1", "12345"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PYTHONPATH=repo_root)
        out = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True, text=True, env=env, timeout=30,
        )
        assert out.returncode == 0, out.stderr
        results.add(out.stdout.strip())
    assert len(results) == 1, f"cache key changed across hash seeds: {results}"


def test_tts_disk_cache_eviction(tmp_path):
    from jarvis.config import Settings

    settings = Settings(
        cache_dir=tmp_path / "cache",
        tts_cache_dir=tmp_path / "tts_cache",
        tts_cache_max_files=5,
    )
    for i in range(8):
        f = settings.tts_cache_dir / f"clip_{i}.mp3"
        f.write_bytes(b"x")
        t = time.time() - (8 - i)
        os.utime(f, (t, t))

    eng = TTSEngine.__new__(TTSEngine)  # bypass __init__ (no pygame.mixer needed)
    eng.cfg = settings
    eng._prune_disk_cache()

    remaining = sorted(p.name for p in settings.tts_cache_dir.glob("*.mp3"))
    assert len(remaining) == 5
    assert "clip_0.mp3" not in remaining
    assert "clip_7.mp3" in remaining


def test_concurrent_reminder_adds_are_not_lost(state):
    """
    Regression test for the lost-update race: many threads adding
    reminders concurrently, plus threads mimicking the background
    monitor's read-modify-write cycle, must not lose any additions.
    """
    n = 100
    errors = []

    def add(i):
        try:
            cmd_reminder_set(state, f"to task {i} in 30 minutes".split())
        except Exception as exc:
            errors.append(exc)

    def monitor_like():
        for _ in range(30):
            with state.reminders_lock:
                reminders = _get_reminders(state)
                _put_reminders(state, reminders)
            time.sleep(0.001)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(n)]
    threads += [threading.Thread(target=monitor_like) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    final = _get_reminders(state)
    assert len(final) == n
    ids = [r["id"] for r in final]
    assert len(ids) == len(set(ids)), "duplicate reminder IDs"


def test_concurrent_timer_adds_are_not_lost(state):
    n = 100
    errors = []

    def add(i):
        try:
            cmd_timer_set(state, "5 minutes".split())
        except Exception as exc:
            errors.append(exc)

    def monitor_like():
        for _ in range(30):
            with state.timers_lock:
                list(state.timers)
            time.sleep(0.001)

    threads = [threading.Thread(target=add, args=(i,)) for i in range(n)]
    threads += [threading.Thread(target=monitor_like) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert len(state.timers) == n
    ids = [t["id"] for t in state.timers]
    assert len(ids) == len(set(ids)), "duplicate timer IDs"
