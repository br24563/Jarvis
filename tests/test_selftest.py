"""Tests for --selftest (cli.py): PASS/FAIL/SKIP classification and exit
code behavior. Uses monkeypatching rather than real hardware/network —
these check the diagnostic's own logic, not the subsystems it inspects.
"""
from __future__ import annotations

import jarvis.cli as cli


def test_selftest_all_pass_returns_zero(monkeypatch):
    # With every subsystem healthy (as far as this process can tell —
    # AI is disabled by default so that check is a SKIP, not a probe),
    # the exit code must be 0.
    code = cli._selftest()
    assert code == 0


def test_selftest_critical_failure_returns_one(monkeypatch):
    class BrokenWhisperModel:
        def __init__(self, *a, **k):
            raise RuntimeError("simulated: no internet to download model")

    monkeypatch.setattr(cli, "WhisperModel", BrokenWhisperModel)
    code = cli._selftest()
    assert code == 1


def test_selftest_noncritical_ai_failure_does_not_affect_exit_code(monkeypatch):
    from jarvis.config import Settings

    orig_init = Settings.__init__

    def patched(self, *a, **k):
        orig_init(self, *a, **k)
        self.ai_enabled = True
        self.ai_base_url = "http://localhost:1/api/generate"  # nothing listening

    monkeypatch.setattr(Settings, "__init__", patched)
    code = cli._selftest()
    assert code == 0


def test_selftest_settings_failure_bails_immediately(monkeypatch):
    from jarvis.config import Settings

    def broken_init(self, *a, **k):
        raise RuntimeError("simulated settings failure")

    monkeypatch.setattr(Settings, "__init__", broken_init)
    code = cli._selftest()
    assert code == 1


def test_selftest_report_classifies_results(capsys):
    cli._selftest()
    out = capsys.readouterr().out
    assert "SELF-TEST" in out
    assert "passed" in out
