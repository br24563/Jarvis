from __future__ import annotations

import pytest

from jarvis.memory import AI_LIMIT, MAX_FACTS, facts_for_ai
from jarvis.storage import data_file


def test_remember_recall_forget(dispatcher):
    say = dispatcher.dispatch
    assert say("remember that I like tea") == "I'll remember: i like tea."
    assert say("remember that i like tea.") == "I already knew that."
    say("remember my sister is called Ana")
    assert "sister" in say("what do you remember")
    assert say("forget that I like tea") == "Forgotten: i like tea."
    assert "tea" not in say("what do you know about me")
    assert "don't remember" in say("forget the moon")


def test_forgetting_asks_which(dispatcher):
    dispatcher.dispatch("remember my sister is Ana")
    dispatcher.dispatch("remember my sister likes jazz")
    assert "Which one?" in dispatcher.dispatch("forget my sister")
    assert dispatcher.dispatch("number 2") == "Forgotten: my sister likes jazz."
    dispatcher.dispatch("remember my sister likes jazz")
    dispatcher.dispatch("forget my sister")
    assert "haven't forgotten" in dispatcher.dispatch("hmm")


def test_forget_everything_leaves_no_copy(dispatcher):
    dispatcher.dispatch("remember a secret thing")
    dispatcher.dispatch("remember another thing")
    assert "Are you sure" in dispatcher.dispatch("forget everything")
    dispatcher.dispatch("yes")
    for p in data_file("x").parent.glob("memory*"):
        assert "secret" not in p.read_text()


def test_memory_has_limits(dispatcher, state):
    from jarvis.memory import _save_facts, cmd_remember
    assert "a lot" in cmd_remember(state, ["x" * 400])
    _save_facts([{"id": i, "text": f"{i} " + "y" * 200} for i in range(MAX_FACTS)])
    assert "full" in cmd_remember(state, ["one", "more"])
    shown = facts_for_ai()
    assert sum(map(len, shown)) <= AI_LIMIT and shown[-1].startswith(str(MAX_FACTS - 1))


def test_the_ai_must_name_what_it_would_forget(dispatcher):
    dispatcher.dispatch("remember my sister is Ana")
    r = dispatcher.run_for_ai("forget", "1")
    assert r.needs_confirmation and "my sister is ana" in r.text
    dispatcher.dispatch("take a note buy batteries")
    dispatcher.cancel_pending()
    dispatcher.dispatch("take a note buy batteries")
    assert "buy batteries" in dispatcher.run_for_ai("delete note", "1").text


@pytest.mark.parametrize("add,after", [
    ("add milk to my shopping list", "On your shopping list: milk."),
    ("add milk, eggs and bread to the grocery list", "On your shopping list: milk, eggs and bread."),
    ("add milk and milk to shopping", "On your shopping list: milk."),
])
def test_lists(dispatcher, add, after):
    assert "Added" in dispatcher.dispatch(add)
    assert dispatcher.dispatch("what's on my shopping list") == after


def test_list_changes(dispatcher):
    say = dispatcher.dispatch
    say("add milk and eggs to my shopping list")
    say("add call the bank to my to-do list")
    assert say("my lists") == "Your lists: shopping (2) and to do (1)."
    assert say("remove Milk from my shopping list") == "Removed milk from your shopping list."
    assert "couldn't find" in say("remove soap from my shopping list")
    assert "Are you sure" in say("clear my shopping list")
    assert say("yes") == "Cleared your shopping list."
    assert "nothing on" in say("what's on my shopping list")


def test_the_ai_can_keep_things_with_and_in_them_together(dispatcher):
    dispatcher.run_for_ai("add to list", "milk; mac and cheese to shopping")
    assert dispatcher.dispatch("what's on my shopping list").endswith("milk and mac and cheese.")


@pytest.mark.parametrize("nonsense", ["add 2 and 3", "add", "remove", "add  to my shopping list"])
def test_unclear_list_requests_change_nothing(dispatcher, nonsense):
    dispatcher.dispatch(nonsense)
    assert "nothing on" in dispatcher.dispatch("what's on my shopping list")
