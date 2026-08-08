"""Regression tests for the AI-fallback response-shape fix (P1 #6): the
README promises support for "any OpenAI-compatible endpoint", but the
original code only parsed Ollama's /api/chat response shape. These test
_extract_ai_reply() directly — no network needed.
"""
from __future__ import annotations

from jarvis.commands import _extract_ai_reply, cmd_ask_ai


def test_extract_ai_reply_ollama_shape():
    data = {"message": {"content": "  Hello from Ollama  "}}
    assert _extract_ai_reply(data) == "Hello from Ollama"


def test_extract_ai_reply_openai_chat_shape():
    data = {"choices": [{"message": {"content": "Hello from an OpenAI-compatible server"}}]}
    assert _extract_ai_reply(data) == "Hello from an OpenAI-compatible server"


def test_extract_ai_reply_openai_legacy_completion_shape():
    data = {"choices": [{"text": "Hello from a legacy completions endpoint"}]}
    assert _extract_ai_reply(data) == "Hello from a legacy completions endpoint"


def test_extract_ai_reply_unrecognised_shape_returns_fallback():
    assert _extract_ai_reply({"unexpected": "shape"}) == "No response from AI."


def test_extract_ai_reply_empty_choices_returns_fallback():
    assert _extract_ai_reply({"choices": []}) == "No response from AI."


def test_cmd_ask_ai_disabled(state):
    state.settings.ai_enabled = False
    response = cmd_ask_ai(state, ["hello"])
    assert "disabled" in response.lower()


def test_cmd_ask_ai_no_args(state):
    state.settings.ai_enabled = True
    response = cmd_ask_ai(state, [])
    assert "what would you like" in response.lower()
