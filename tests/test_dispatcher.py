from __future__ import annotations


def test_registers_many_commands(state):
    # The original single-file script registered ~150 commands; this guards
    # against a bad split silently dropping a whole section.
    assert len(state.commands) > 100


def test_exact_match(dispatcher):
    response = dispatcher.dispatch("what time is it")
    assert "time is" in response.lower()


def test_unknown_command_falls_through(dispatcher):
    response = dispatcher.dispatch("asdkjhasdkjhasdkjh nonsense query")
    assert "didn't understand" in response.lower()


def test_fuzzy_match_typo(dispatcher):
    # Slight misspelling of a known trigger should still resolve via the
    # rapidfuzz fallback tier rather than falling through to "didn't
    # understand".
    response = dispatcher.dispatch("tell me a jok")
    assert "didn't understand" not in response.lower()


def test_help_lists_categories(dispatcher):
    response = dispatcher.dispatch("help")
    assert "Available Commands" in response


def test_dangerous_command_does_not_crash_dispatch(dispatcher):
    # Dangerous commands (shutdown, restart, ...) should still round-trip
    # through the dispatcher without raising, even though we don't want to
    # actually let them execute in a test run.
    response = dispatcher.dispatch("cancel shutdown")
    assert isinstance(response, str)
