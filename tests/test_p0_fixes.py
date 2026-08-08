"""Regression tests for the P0 fixes: dangerous-command confirmation gate,
and removal of shell=True from the user-controlled app-launch path.
"""
from __future__ import annotations

import subprocess

from jarvis import utils as utils_mod


def test_dangerous_command_requires_confirmation(state, dispatcher):
    response = dispatcher.dispatch("shutdown")
    assert "are you sure" in response.lower()
    assert state.pending_confirmation is not None
    # It must NOT have run yet.
    assert state.running is True


def test_unrelated_query_during_pending_confirmation_cancels(state, dispatcher):
    dispatcher.dispatch("shutdown")
    response = dispatcher.dispatch("what time is it")
    assert "cancelled" in response.lower()
    assert state.pending_confirmation is None


def test_explicit_yes_confirms_and_runs(state, dispatcher):
    dispatcher.dispatch("cancel shutdown")  # non-dangerous, just to warm cache
    dispatcher.dispatch("shutdown")
    response = dispatcher.dispatch("yes")
    assert "cancelled" not in response.lower()
    assert state.pending_confirmation is None


def test_non_dangerous_commands_run_immediately(dispatcher):
    response = dispatcher.dispatch("what time is it")
    assert "time is" in response.lower()


def test_run_command_is_flagged_dangerous(state):
    assert state.commands["run command"].dangerous is True


def test_run_command_requires_confirmation_before_executing(state, dispatcher):
    response = dispatcher.dispatch("shell echo hello")
    assert "are you sure" in response.lower()
    assert state.pending_confirmation is not None


def test_open_application_never_uses_shell_true(monkeypatch):
    """
    _open_application() receives arbitrary user text (voice transcript or
    typed) whenever the requested app isn't in the known _APP_MAP. It must
    never pass that text through shell=True, or shell metacharacters like
    `&&` would be interpreted instead of treated as a literal, invalid
    program name.
    """
    calls = []

    def fake_popen(args, **kwargs):
        calls.append(("Popen", args, kwargs))
        class P:
            returncode = 0
        return P()

    def fake_run(args, **kwargs):
        calls.append(("run", args, kwargs))
        class R:
            returncode = 1
            stdout = ""
        return R()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(utils_mod, "IS_WINDOWS", False)
    monkeypatch.setattr(utils_mod, "IS_LINUX", True)
    monkeypatch.setattr(utils_mod, "IS_MACOS", False)

    payload = "true && rm -rf /tmp/should-not-run"
    ok, detail = utils_mod._open_application(payload)

    for kind, args, kwargs in calls:
        assert kwargs.get("shell") is not True, f"shell=True used: {kind} {args}"
        assert isinstance(args, list), f"non-list args (implies a shell string): {args}"

    if calls:
        # If "true" resolved on this system, the injection tokens must have
        # arrived as inert, literal argv elements — not shell syntax.
        _, args, _ = calls[0]
        assert "&&" in args
