"""The AI tool loop, exercised through the real SDK against a local HTTP
server that plays back scripted streams, so request shapes are checked too.
"""
from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

anthropic = pytest.importorskip("anthropic")

from jarvis.brain import Brain, create_brain
from jarvis.models import AiCommandResult, BrainUnavailable

KEY = "sk-ant-test-do-not-log"


def text(*parts):
    return {"type": "text", "parts": parts}


def tool(name, _id="toolu_1", **inputs):
    return {"type": "tool_use", "id": _id, "name": name, "input": inputs}


def run(command, arguments="", _id="toolu_1"):
    return tool("run_command", _id, command=command, arguments=arguments)


def reply(*blocks, stop="end_turn", tokens=100):
    return {"blocks": blocks, "stop": stop, "tokens": tokens}


class FakeClaude:
    """Plays back replies in order; records request bodies and headers."""

    def __init__(self):
        self.script, self.requests, self.headers = [], [], []
        self.gate = None     # Event: hold the stream after the first text part
        self.reached = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.requests.append(body)
                outer.headers.append(dict(self.headers))
                step = outer.script.pop(0)
                if isinstance(step, int):
                    data = json.dumps({"type": "error", "error": {
                        "type": "x", "message": "scripted failure"}}).encode()
                    self.send_response(step)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(data)))
                    self.send_header("x-should-retry", "false")
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                try:
                    for event in outer._events(step):
                        self.wfile.write(f"event: {event['type']}\ndata: "
                                         f"{json.dumps(event)}\n\n".encode())
                        self.wfile.flush()
                        if (outer.gate and event["type"] == "content_block_delta"
                                and not outer.reached.is_set()):
                            outer.reached.set()
                            outer.gate.wait(10)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @staticmethod
    def _events(step):
        yield {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "content": [],
            "model": "claude-opus-5-6", "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": step["tokens"], "output_tokens": 1}}}
        thinking = {"type": "thinking", "thinking": "", "signature": "c2ln"}
        for i, block in enumerate([thinking, *step["blocks"]]):
            start = {k: v for k, v in block.items() if k != "parts"}
            deltas = []
            if block["type"] == "text":
                start["text"] = ""
                deltas = [{"type": "text_delta", "text": p} for p in block["parts"]]
            elif block["type"] == "tool_use":
                start["input"] = {}
                deltas = [{"type": "input_json_delta",
                           "partial_json": json.dumps(block["input"])}]
            yield {"type": "content_block_start", "index": i, "content_block": start}
            for d in deltas:
                yield {"type": "content_block_delta", "index": i, "delta": d}
            yield {"type": "content_block_stop", "index": i}
        yield {"type": "message_delta", "delta": {"stop_reason": step["stop"],
               "stop_sequence": None}, "usage": {"output_tokens": 5}}
        yield {"type": "message_stop"}


@pytest.fixture()
def claude():
    fake = FakeClaude()
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


class Commands:
    def __init__(self):
        self.ran, self.results, self.hook = [], {}, None

    def __call__(self, name, arguments):
        self.ran.append((name, arguments))
        if self.hook:
            self.hook()
        return self.results.get(name, AiCommandResult(f"did {name}"))


@pytest.fixture()
def commands():
    return Commands()


@pytest.fixture()
def brain(state, claude, commands):
    client = anthropic.Anthropic(api_key=KEY, base_url=claude.url, max_retries=0)
    return Brain(state, commands, client=client)


def last_user_text(request):
    content = request["messages"][-1]["content"]
    return content if isinstance(content, str) else json.dumps(content)


def test_answer_streams_in_pieces(brain, claude):
    claude.script = [reply(text("Paris ", "is the ", "capital."))]
    heard = []
    assert brain.ask("capital of france?", heard.append) == "Paris is the capital."
    assert heard == ["Paris ", "is the ", "capital."]


def test_request_shape(brain, claude, state):
    claude.script = [reply(text("Hi."))]
    brain.ask("hello there")
    r = claude.requests[0]
    assert r["model"] == "claude-opus-5-6"
    assert r["output_config"] == {"effort": "low"}
    assert "thinking" not in r and "tool_choice" not in r
    names = [t["name"] for t in r["tools"]]
    assert names == ["run_command", "end_conversation", "web_search"]
    listing = json.dumps(r["system"])
    assert "set timer" in listing and "enable ai" not in listing
    assert "hello there" in last_user_text(r)


def test_settings_change_the_request(brain, claude, state):
    state.settings.ai_web_search = False
    state.settings.ai_claude_model = "claude-haiku-5-5"
    claude.script = [reply(text("Hi."))]
    brain.ask("hello")
    r = claude.requests[0]
    assert r["model"] == "claude-haiku-5-5"
    assert "web_search" not in [t["name"] for t in r["tools"]]


def test_two_commands_in_one_request(brain, claude, commands):
    claude.script = [
        reply(run("open app", "spotify", "toolu_a"), run("volume up", "", "toolu_b"),
              stop="tool_use"),
        reply(text("Spotify is opening, a bit louder.")),
    ]
    assert brain.ask("open spotify and turn it up") == "Spotify is opening, a bit louder."
    assert commands.ran == [("open app", "spotify"), ("volume up", "")]
    results = claude.requests[1]["messages"][-1]
    assert results["role"] == "user"
    assert [b["tool_use_id"] for b in results["content"]] == ["toolu_a", "toolu_b"]
    assert {b["type"] for b in results["content"]} == {"tool_result"}


def test_failed_command_is_reported_as_an_error(brain, claude, commands):
    commands.results["volume up"] = AiCommandResult("no speakers", ok=False)
    claude.script = [reply(run("volume up"), stop="tool_use"), reply(text("I couldn't."))]
    brain.ask("louder")
    block = claude.requests[1]["messages"][-1]["content"][0]
    assert block["is_error"] is True and "no speakers" in json.dumps(block)


@pytest.mark.parametrize("inputs", [
    {}, {"command": 7}, {"command": "volume up", "arguments": ["x"]},
])
def test_malformed_tool_input_runs_nothing(brain, claude, commands, inputs):
    claude.script = [reply(tool("run_command", **inputs), stop="tool_use"), reply(text("Hm."))]
    brain.ask("louder")
    assert commands.ran == []
    assert claude.requests[1]["messages"][-1]["content"][0]["is_error"] is True


def test_history_only_ever_grows(brain, claude):
    claude.script = [reply(run("time"), stop="tool_use"), reply(text("Two.")),
                     reply(text("Tea."))]
    brain.ask("what time is it roughly")
    brain.ask("and what should I drink")
    before, after = claude.requests[1]["messages"], claude.requests[2]["messages"]
    assert after[:len(before)] == before
    assert after[len(before)]["role"] == "assistant"
    assert claude.requests[1]["system"] == claude.requests[2]["system"]
    assert claude.requests[1]["tools"] == claude.requests[2]["tools"]
    assert any(b["type"] == "thinking" for b in after[1]["content"])


def test_confirmation_is_the_last_word(brain, claude, commands):
    commands.results["delete"] = AiCommandResult(
        'Are you sure you want to "delete a.txt"?', needs_confirmation=True)
    claude.script = [reply(text("Okay."), run("delete", "a.txt"), stop="tool_use")]
    heard = []
    out = brain.ask("bin a.txt", heard.append)
    assert out.endswith('Are you sure you want to "delete a.txt"?')
    assert "".join(heard) == out
    assert len(claude.requests) == 1


def test_after_a_confirmation_the_outcome_is_known(brain, claude, commands):
    commands.results["delete"] = AiCommandResult("Sure?", needs_confirmation=True)
    claude.script = [reply(run("delete", "a.txt"), stop="tool_use"), reply(text("Yes."))]
    brain.ask("bin a.txt")
    brain.note("yes", "Deleted: a.txt")
    brain.ask("is it gone")
    r = claude.requests[1]
    assert len(r["messages"]) == 1, "a turn that did not finish is carried over as text"
    assert "bin a.txt" in last_user_text(r) and "Deleted: a.txt" in last_user_text(r)


def test_instant_commands_are_passed_along_once(brain, claude):
    claude.script = [reply(text("A.")), reply(text("B."))]
    brain.note("set a timer for ten minutes", "Timer #1 set for 10 minutes.")
    brain.ask("make it fifteen")
    brain.ask("thanks a lot for that")
    assert "Timer #1" in json.dumps(claude.requests[0]["messages"][-1])
    assert "Timer #1" not in json.dumps(claude.requests[1]["messages"][-1])


def test_end_conversation(brain, claude, state):
    claude.script = [reply(tool("end_conversation"), stop="tool_use")]
    assert brain.ask("so anyway I told her about it") == ""
    assert state.conversation_over is True
    assert len(claude.requests) == 1


def test_unreachable_before_doing_anything(brain, claude):
    claude.script = [529]
    with pytest.raises(BrainUnavailable):
        brain.ask("hello")
    claude.script = [reply(text("Back."))]
    assert brain.ask("hello again") == "Back."


@pytest.mark.parametrize("status,expect", [
    (401, "sign"), (429, "busy"), (404, "model"), (400, "rejected"), (500, "trouble"),
])
def test_failures_are_explained(brain, claude, status, expect):
    claude.script = [status]
    with pytest.raises(BrainUnavailable) as e:
        brain.ask("hello")
    assert expect in str(e.value).lower()


def test_no_connection(state, commands):
    client = anthropic.Anthropic(api_key=KEY, base_url="http://127.0.0.1:9", max_retries=0)
    with pytest.raises(BrainUnavailable, match="reach"):
        Brain(state, commands, client=client).ask("hello")


def test_failure_after_a_command_never_repeats_it(brain, claude, commands):
    claude.script = [reply(run("volume up"), stop="tool_use"), 500]
    out = brain.ask("louder")
    assert "sorry" in out.lower()
    assert commands.ran == [("volume up", "")]
    claude.script = [reply(text("Done already."))]
    brain.ask("did it work")
    assert "volume up" in last_user_text(claude.requests[-1])


def test_pause_turn_resumes(brain, claude):
    claude.script = [reply(text("Looking. "), stop="pause_turn"), reply(text("Found it."))]
    assert "Found it." in brain.ask("search for it")
    assert claude.requests[1]["messages"][-1]["role"] == "assistant"


@pytest.mark.parametrize("stop", ["refusal", "max_tokens", "schema_enforcement_failed"])
def test_cut_off_replies_run_no_commands(brain, claude, commands, stop):
    claude.script = [reply(run("volume up"), stop=stop)]
    assert brain.ask("louder")
    assert commands.ran == []


def test_runaway_loop_stops(brain, claude, commands):
    claude.script = [reply(run("volume up"), stop="tool_use")] * 50
    assert "stopped" in brain.ask("louder").lower()
    assert len(claude.requests) <= 12


def test_cancel_stops_a_reply_and_everything_after(brain, claude, commands):
    claude.gate = threading.Event()
    claude.script = [reply(text("Well, ", "it is a long story."), run("volume up"),
                           stop="tool_use")]
    heard, out = [], []
    t = threading.Thread(target=lambda: out.append(brain.ask("tell me", heard.append)))
    t.start()
    assert claude.reached.wait(5)
    brain.cancel()
    claude.gate.set()
    t.join(5)
    assert not t.is_alive()
    assert commands.ran == []
    assert "long story" not in "".join(heard)


def test_cancel_between_two_commands(brain, claude, commands):
    commands.hook = brain.cancel
    claude.script = [reply(run("open app", "spotify", "a"), run("volume up", "", "b"),
                           stop="tool_use")]
    brain.ask("open spotify and turn it up")
    assert commands.ran == [("open app", "spotify")]
    assert len(claude.requests) == 1


def test_a_cancelled_failure_does_not_fall_back(brain, claude, commands):
    """Falling back would run the command the user just called off."""
    claude.gate = threading.Event()
    claude.script = [reply(text("a", "b"))]
    result = []

    def ask():
        try:
            result.append(brain.ask("hello"))
        except BaseException as exc:
            result.append(exc)

    t = threading.Thread(target=ask)
    t.start()
    assert claude.reached.wait(5)
    brain.cancel()
    claude.server.shutdown()
    claude.gate.set()
    t.join(5)
    assert result and isinstance(result[0], str)


def test_after_cancel_the_next_request_knows_what_happened(brain, claude, commands):
    commands.hook = brain.cancel
    claude.script = [reply(run("open app", "spotify"), stop="tool_use"), reply(text("Ok."))]
    brain.ask("open spotify and shuffle my playlist")
    commands.hook = None
    assert brain.ask("actually make it jazz") == "Ok."
    r = claude.requests[-1]
    assert len(r["messages"]) == 1
    assert "shuffle my playlist" in last_user_text(r) and "spotify" in last_user_text(r)


def test_long_and_stale_conversations_restart(brain, claude, monkeypatch):
    claude.script = [reply(text("One."), tokens=70_000), reply(text("Two.")), reply(text("Three."))]
    brain.ask("first question")
    brain.ask("second question")
    assert len(claude.requests[1]["messages"]) == 1
    assert "first question" in last_user_text(claude.requests[1])
    import jarvis.brain as mod
    real = mod.time.monotonic
    monkeypatch.setattr(mod.time, "monotonic", lambda: real() + 11 * 60)
    brain.ask("third question")
    assert len(claude.requests[2]["messages"]) == 1
    assert "second question" in last_user_text(claude.requests[2])


def test_key_never_reaches_the_log(brain, claude, caplog):
    caplog.set_level(logging.DEBUG)
    claude.script = [reply(text("Hi.")), 401]
    brain.ask("hello")
    with pytest.raises(BrainUnavailable):
        brain.ask("hello")
    assert KEY in {v.removeprefix("Bearer ") for v in claude.headers[0].values()}, "key was used"
    assert KEY not in caplog.text


def test_no_credentials_means_no_brain(state, dispatcher):
    assert create_brain(state, dispatcher) is None


def test_key_in_environment_is_enough(state, dispatcher, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    brain = create_brain(state, dispatcher)
    assert brain is not None and brain.available
    assert KEY not in json.dumps(state.settings.__dict__, default=str)


def test_no_sdk_means_no_brain(state, dispatcher, monkeypatch):
    import jarvis.brain as mod
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(mod, "anthropic", None)
    assert create_brain(state, dispatcher) is None


def test_cancel_while_a_question_is_being_staged(brain, claude, commands, state):
    """A "yes" to something else later must not confirm it."""
    commands.results["delete"] = AiCommandResult("Sure?", needs_confirmation=True)

    def hook():
        brain.cancel()
        state.pending_confirmation = (state.commands["delete"], ["a.txt"])
    commands.hook = hook
    claude.script = [reply(run("delete", "a.txt"), stop="tool_use")]
    assert "Sure?" not in brain.ask("bin a.txt")
    assert state.pending_confirmation is None


@pytest.mark.parametrize("model,has_fallback", [
    ("claude-opus-5-6", True), ("claude-sonnet-5-6", True), ("claude-haiku-5-5", False),
])
def test_fallback_only_where_supported(brain, claude, state, model, has_fallback):
    state.settings.ai_claude_model = model
    claude.script = [reply(text("Hi."))]
    brain.ask("hello")
    assert ("fallbacks" in claude.requests[0]) is has_fallback


def test_memories_open_every_conversation_and_never_change_it(brain, claude, dispatcher):
    dispatcher.dispatch("remember my sister is called Ana")
    claude.script = [reply(text("Hi.")), reply(text("Yes."))]
    brain.ask("hello")
    dispatcher.dispatch("remember I like tea")
    brain.ask("who is Ana")
    first, second = (r["messages"] for r in claude.requests)
    assert "called ana" in json.dumps(first)
    assert second[:1] == first and "called ana" not in json.dumps(second[-1])
    assert claude.requests[0]["system"] == claude.requests[1]["system"]
