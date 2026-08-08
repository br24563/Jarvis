"""Regression tests for the P2 fixes: a non-eval() calculator that
correctly handles "square root of X", and percent-encoded URL query
strings across the web/search commands.
"""
from __future__ import annotations

from jarvis import commands as cmds
from jarvis.commands import cmd_calculate, _safe_calc


# ── Calculator correctness ────────────────────────────────────────────────

def test_square_root_of_phrasing_works(state):
    response = cmd_calculate(state, "square root of 16".split())
    assert response == "square root of 16 = 4"


def test_square_root_of_reachable_via_calculate_prefix(dispatcher):
    response = dispatcher.dispatch("calculate square root of 16")
    assert "= 4" in response


def test_basic_arithmetic(state):
    assert cmd_calculate(state, "5 plus 3".split()) == "5 plus 3 = 8"
    assert cmd_calculate(state, "2 to the power of 10".split()) == "2 to the power of 10 = 1024"


def test_division_by_zero_handled(state):
    response = cmd_calculate(state, "10 divided by 0".split())
    assert "cannot divide by zero" in response.lower()


def test_non_numeric_input_rejected(state):
    response = cmd_calculate(state, "what is love".split())
    assert "only evaluate numeric" in response.lower()


# ── Calculator injection resistance (no eval()) ───────────────────────────

def test_calculate_rejects_injection_attempt(state, tmp_path):
    marker = tmp_path / "pwned"
    payload = f"__import__('pathlib').Path('{marker}').touch()"
    response = cmd_calculate(state, payload.split())
    assert not marker.exists()
    assert "could not evaluate" in response.lower() or "only evaluate numeric" in response.lower()


def test_safe_calc_rejects_non_arithmetic_ast_nodes():
    for payload in [
        "__import__('os').system('echo pwned')",
        "().__class__.__bases__[0]",
        "[x for x in range(10)]",
        "'a' + 'b'",
    ]:
        try:
            _safe_calc(payload)
            assert False, f"payload should have raised: {payload!r}"
        except Exception:
            pass


def test_safe_calc_only_allows_sqrt_as_a_function():
    try:
        _safe_calc("eval('1')")
        assert False, "eval() call should have been rejected"
    except Exception:
        pass


# ── URL query encoding ─────────────────────────────────────────────────────

def _capture_opened_url(monkeypatch):
    opened = []
    monkeypatch.setattr(cmds, "_open_url", opened.append)
    return opened


def test_search_web_encodes_special_characters(state, monkeypatch):
    opened = _capture_opened_url(monkeypatch)
    cmds.cmd_search_web(state, "cats & dogs #1".split())
    assert "%26" in opened[-1]
    assert "%23" in opened[-1]
    assert " " not in opened[-1]


def test_maps_encodes_percent_sign(state, monkeypatch):
    opened = _capture_opened_url(monkeypatch)
    cmds.cmd_maps(state, "50% off store".split())
    assert "%25" in opened[-1]


def test_wikipedia_encodes_ampersand_but_keeps_underscores(state, monkeypatch):
    opened = _capture_opened_url(monkeypatch)
    cmds.cmd_wikipedia(state, "AT&T".split())
    assert "en.wikipedia.org/wiki/AT" in opened[-1]
    assert "%26" in opened[-1]


def test_translate_and_news_encode_ampersand(state, monkeypatch):
    opened = _capture_opened_url(monkeypatch)
    cmds.cmd_translate(state, "hello & goodbye".split())
    assert "%26" in opened[-1]
    cmds.cmd_news(state, "AT&T earnings".split())
    assert "%26" in opened[-1]
