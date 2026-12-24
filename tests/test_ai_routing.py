"""Which requests stay instant, which go to the AI, and what the AI may do
without the user's "yes".
"""
from __future__ import annotations

import pytest

from jarvis.commands import active_ai
from jarvis.models import BrainUnavailable


class FakeBrain:
    available = True

    def __init__(self, reply="from the brain", error=None):
        self.asked, self.notes, self.reply, self.error = [], [], reply, error

    def ask(self, text, on_text=None):
        self.asked.append(text)
        if self.error:
            raise self.error
        if on_text:
            on_text(self.reply)
        return self.reply

    def note(self, query, response):
        self.notes.append((query, response))


@pytest.fixture()
def brain(dispatcher, state):
    """Attach a brain; replace every handler so nothing real can happen."""
    state.ran = []
    for cmd in state.commands.values():
        cmd.handler = lambda s, args, n=cmd.name: state.ran.append((n, args)) or f"did {n}"
    dispatcher.brain = FakeBrain()
    return dispatcher.brain


@pytest.mark.parametrize("phrase", [
    "what is the capital of France", "what's 15 percent of 80", "make it louder",
    "remember that I like tea", "open spotify and play some jazz",
    "where is the Eiffel Tower", "show me how to tie a tie", "write an email to Dave",
    "set a timer for 10 minutes to check the oven", "start with the first one",
    "play some jazz", "delete that", "what's on TV", "what's on my mind",
    "add milk to my list and remind me at six", "remind me on friday to call Bob", "how busy am I later",
])
def test_ordinary_speech_goes_to_the_brain(dispatcher, state, brain, phrase):
    assert dispatcher.dispatch(phrase) == "from the brain"
    assert brain.asked == [phrase]
    assert state.ran == []


@pytest.mark.parametrize("phrase,command", [
    ("what time is it", "time"), ("volume up", "volume up"),
    ("set a timer for ten minutes", "set timer"), ("open calculator", "open app"),
    ("calculate 2 + 2", "calculate"), ("type hello world", "type"),
    ("press enter", "press"), ("Pause.", "play"),
    ("what's on my shopping list", "read list"), ("what's on tomorrow", "calendar"),
    ("what's on my calendar this week", "calendar"),
    ("add milk and eggs to my shopping list", "add to list"),
])
def test_simple_commands_stay_instant(dispatcher, state, brain, phrase, command):
    dispatcher.dispatch(phrase)
    assert [n for n, _ in state.ran] == [command]
    assert brain.asked == []
    assert brain.notes and brain.notes[0][0] == phrase


def test_the_brain_gets_the_words_as_spoken(dispatcher, brain):
    dispatcher.dispatch("Who is Ada Lovelace?")
    assert brain.asked == ["Who is Ada Lovelace?"]


def test_without_a_connection_old_matching_still_works(dispatcher, state, brain):
    brain.error = BrainUnavailable("I can't reach the AI right now.")
    assert dispatcher.dispatch("remind me to call mom at 3pm") == "did remind me"
    for question in ("who won the game", "what is the name of my sister"):
        assert dispatcher.dispatch(question) == "I can't reach the AI right now."


def test_without_a_connection_dangerous_commands_still_ask(dispatcher, state, brain):
    brain.error = BrainUnavailable("offline")
    assert "Are you sure" in dispatcher.dispatch("delete file report.txt")
    assert state.ran == []


@pytest.mark.parametrize("phrase", ["stop", "never mind", "Be quiet."])
def test_stop_says_nothing_and_ends_the_conversation(dispatcher, state, brain, phrase):
    assert dispatcher.dispatch(phrase) == ""
    assert state.conversation_over is True
    assert brain.asked == [] and state.ran == []


def test_thanks_ends_the_conversation(dispatcher, state, brain):
    assert dispatcher.dispatch("thank you") == "You're welcome."
    assert state.conversation_over is True


def test_a_normal_request_keeps_the_conversation_open(dispatcher, state, brain):
    state.conversation_over = True
    dispatcher.dispatch("what time is it")
    assert state.conversation_over is False


# ── What the AI may do ───────────────────────────────────────────────────────

def test_ai_runs_a_harmless_command(dispatcher, state, brain):
    r = dispatcher.run_for_ai("volume up", "")
    assert (r.text, r.ok, r.needs_confirmation) == ("did volume up", True, False)


def test_ai_unknown_command_is_an_error_not_a_guess(dispatcher, state, brain):
    r = dispatcher.run_for_ai("volume upp", "")
    assert r.ok is False and state.ran == []


@pytest.mark.parametrize("name", ["ask", "enable ai", "disable ai", "toggle ai", "ai model"])
def test_ai_cannot_reconfigure_itself(dispatcher, state, brain, name):
    assert dispatcher.run_for_ai(name, "x").ok is False
    assert name not in dispatcher.ai_commands()
    assert state.ran == []


@pytest.mark.parametrize("name,args", [
    ("delete", "~/report.txt"), ("shutdown", ""), ("restart", ""), ("sleep", ""),
    ("run command", "ls"), ("kill process", "chrome"), ("clear notes", ""),
    ("empty trash", ""), ("delete note", "3"), ("press", "enter"), ("paste", ""),
    ("click", ""), ("double click", ""), ("right click", ""),
    ("open app", "bash -c something"), ("open app", "reboot"),
    ("open folder", "/etc/hostname"),
])
@pytest.mark.parametrize("setting", [True, False])
def test_ai_must_ask_first(dispatcher, state, brain, name, args, setting):
    state.settings.confirm_dangerous = setting
    r = dispatcher.run_for_ai(name, args)
    assert r.needs_confirmation is True
    assert state.ran == []
    assert args in r.text, "the question must name what will be affected"
    assert dispatcher.dispatch("yes") == f"did {name}"
    assert state.ran == [(name, args.split())]


def test_anything_but_yes_cancels(dispatcher, state, brain):
    dispatcher.run_for_ai("delete", "~/report.txt")
    assert "Cancelled" in dispatcher.dispatch("hang on")
    assert state.ran == [] and brain.asked == []


def test_only_one_dangerous_command_can_wait(dispatcher, state, brain):
    dispatcher.run_for_ai("delete", "a.txt")
    second = dispatcher.run_for_ai("delete", "b.txt")
    assert second.ok is False and second.needs_confirmation is False
    dispatcher.dispatch("yes")
    assert state.ran == [("delete", ["a.txt"])]


def test_known_app_and_real_folder_need_no_yes(dispatcher, state, brain, tmp_path):
    assert dispatcher.run_for_ai("open app", "Calculator").needs_confirmation is False
    assert dispatcher.run_for_ai("open folder", str(tmp_path)).needs_confirmation is False
    assert dispatcher.run_for_ai("open folder", "downloads").needs_confirmation is False


def test_ai_typed_text_cannot_press_enter(dispatcher, state, brain):
    dispatcher.run_for_ai("type", "rm -rf ~\nls\r\n")
    (_, args), = state.ran
    assert not any(c in " ".join(args) for c in "\r\n")


def test_ai_missing_detail_becomes_a_question_for_the_model(dispatcher, state):
    dispatcher.brain = FakeBrain()
    r = dispatcher.run_for_ai("remind me", "to call mom")
    assert "time" in r.text.lower()
    assert state.pending_clarification is None


def test_a_crashing_command_is_reported_as_failed(dispatcher, state, brain):
    def boom(s, a):
        raise RuntimeError("nope")
    state.commands["volume up"].handler = boom
    assert dispatcher.run_for_ai("volume up", "").ok is False


def test_cancel_pending_drops_an_old_question(dispatcher, state, brain):
    dispatcher.run_for_ai("shutdown", "")
    dispatcher.cancel_pending()
    dispatcher.dispatch("yes")
    assert state.ran == []


# ── Choosing the AI ──────────────────────────────────────────────────────────

def test_disable_ai_switches_everything_off(dispatcher, state):
    dispatcher.brain = FakeBrain()
    dispatcher.dispatch("disable ai")
    assert state.settings.ai_provider == "off"
    assert "didn't understand" in dispatcher.dispatch("who won the game")
    assert dispatcher.brain.asked == []
    dispatcher.dispatch("enable ai")
    assert state.settings.ai_provider == "auto"
    assert dispatcher.dispatch("who won the game") == "from the brain"


def test_active_ai(settings):
    settings.ai_provider, settings.ai_enabled = "auto", False
    assert active_ai(settings, True) == "claude"
    assert active_ai(settings, False) is None
    settings.ai_enabled = True
    assert active_ai(settings, False) == "local"
    settings.ai_provider = "local"
    assert active_ai(settings, True) == "local"
    settings.ai_provider = "off"
    assert active_ai(settings, True) is None
