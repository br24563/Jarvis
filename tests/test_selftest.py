"""Tests for --selftest (cli.py): PASS/FAIL/SKIP classification and exit
code behavior. Uses monkeypatching rather than real hardware/network —
these check the diagnostic's own logic, not the subsystems it inspects.
"""
from __future__ import annotations

import pytest

import jarvis.cli as cli
from jarvis.config import Settings


@pytest.fixture(autouse=True)
def healthy_subsystems(monkeypatch, tmp_path):
    """No model download, no voice service, no real settings file."""
    class Voice:
        def __init__(self, *a, **k):
            pass

        async def save(self, path):
            with open(path, "wb") as f:
                f.write(b"audio")

    monkeypatch.setattr(cli, "WhisperModel", lambda *a, **k: object())
    monkeypatch.setattr(cli.edge_tts, "Communicate", Voice)
    monkeypatch.setattr(Settings, "load", classmethod(lambda cls, path=None: cls()))
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")


def test_selftest_without_a_sign_in_skips_claude(capsys):
    assert cli._selftest() == 0
    assert "[SKIP] Claude: not signed in" in capsys.readouterr().out


@pytest.mark.parametrize("status,expected", [
    (200, "[PASS] Claude"), (401, "[FAIL] Claude: My AI sign-in isn't working"),
])
def test_selftest_checks_the_claude_sign_in(monkeypatch, capsys, status, expected):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    pytest.importorskip("anthropic")
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            paths.append(self.path)
            body = json.dumps({"type": "model", "id": "claude-opus-5-6", "display_name": "x",
                               "created_at": "2026-01-01T00:00:00Z"}).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    try:
        assert cli._selftest() == 0, "Claude is optional"
    finally:
        server.shutdown()
        server.server_close()
    assert expected in capsys.readouterr().out
    assert all("/models/claude-opus-5-6" in p for p in paths)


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
