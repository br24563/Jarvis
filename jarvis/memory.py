"""What Jarvis keeps between sessions: lasting facts about the user, and lists.

Both live in ~/.jarvis on this computer. Facts are shown to the AI at the start
of each conversation (see Brain._compose); lists only when it asks for one.
"""
from __future__ import annotations

from .deps import datetime, re
from .models import ClarificationNeeded, JarvisState
from .storage import data_file, load_json, save_json

MAX_FACTS = 200
MAX_LENGTH = 300
AI_LIMIT = 6000        # characters of facts sent with a conversation


# ── Facts ────────────────────────────────────────────────────────────────────

def _facts() -> list[dict]:
    return [f for f in load_json(data_file("memory.json"), [], "memories")
            if isinstance(f, dict) and "id" in f and "text" in f]


def _save_facts(facts: list[dict]) -> None:
    save_json(data_file("memory.json"), facts, private=True)


def facts_for_ai() -> list[str]:
    """Newest facts first if they don't all fit; otherwise in order."""
    chosen: list[str] = []
    size = 0
    for fact in reversed(_facts()):
        size += len(fact["text"])
        if size > AI_LIMIT:
            break
        chosen.append(fact["text"])
    return chosen[::-1]


def cmd_remember(state: JarvisState, args: list[str]) -> str:
    text = re.sub(r"^(?:that|this:?)\s+", "", " ".join(args), flags=re.I).strip(" .")
    if not text:
        return "What should I remember?"
    if len(text) > MAX_LENGTH:
        return "That's a lot to remember in one go. Take a note instead."
    facts = _facts()
    if any(f["text"].lower() == text.lower() for f in facts):
        return "I already knew that."
    if len(facts) >= MAX_FACTS:
        return "My memory is full. Ask me what I remember, and tell me what to forget."
    facts.append({"id": max((f["id"] for f in facts), default=0) + 1, "text": text,
                  "at": datetime.datetime.now().isoformat(timespec="seconds")})
    _save_facts(facts)
    return f"I'll remember: {text}."


def cmd_memories(state: JarvisState, args: list[str]) -> str:
    facts = _facts()
    if not facts:
        return "I don't have anything about you in memory yet."
    return "Here's what I remember:\n" + "\n".join(f"  #{f['id']}: {f['text']}" for f in facts)


def _matching(args: list[str]) -> list[dict]:
    text = re.sub(r"^(?:that|about|memory|number)\s+", "", " ".join(args).lower()).strip(" .#")
    facts = _facts()
    if text.isdigit():
        return [f for f in facts if f["id"] == int(text)]
    exact = [f for f in facts if f["text"].lower() == text]
    words = re.findall(r"\w+", text)
    return exact or [f for f in facts if words and all(
        re.search(rf"\b{re.escape(w)}", f["text"].lower()) for w in words)]


def describe_forget(state: JarvisState, args: list[str]) -> str:
    return "forget: " + ("; ".join(f["text"] for f in _matching(args)) or " ".join(args))


def cmd_forget(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I forget?"
    found = _matching(args)
    if not found:
        return "I don't remember anything like that."
    if len(found) > 1:
        def which(state: JarvisState, answer: str) -> str:
            number = re.search(r"\d+", answer)
            if number and int(number[0]) in {f["id"] for f in found}:
                return cmd_forget(state, [number[0]])
            return "Okay, I haven't forgotten anything."
        options = "; ".join(f"number {f['id']}, {f['text']}" for f in found[:5])
        raise ClarificationNeeded(f"Which one? {options}.", resume=which)
    _save_facts([f for f in _facts() if f["id"] != found[0]["id"]])
    return f"Forgotten: {found[0]['text']}."


def cmd_forget_everything(state: JarvisState, args: list[str]) -> str:
    _save_facts([])
    return "I've forgotten everything I knew about you."


# ── Lists ────────────────────────────────────────────────────────────────────

_LIST = r"(?:(?:my|the|our|a) )?(?P<list>.+?)(?: list)?"
_ADD = re.compile(rf"(?P<items>.+) (?:to|on|onto) {_LIST}", re.I)
_REMOVE = re.compile(rf"(?P<items>.+) (?:from|off) {_LIST}", re.I)
# Unmistakably a list, so safe to act on without asking the AI
SPOKEN_ADD = re.compile(r".+ (?:to|on) (?:my|the|our) (?:\S+ ){1,2}list")
_SAME_LIST = {"grocery": "shopping", "groceries": "shopping", "shop": "shopping",
              "todo": "to do", "to-do": "to do", "task": "to do", "tasks": "to do",
              "": "to do"}


def _lists() -> dict[str, list[str]]:
    data = load_json(data_file("lists.json"), {}, "lists")
    return {k: [str(i) for i in v] for k, v in data.items() if isinstance(v, list)}


def _save_lists(lists: dict[str, list[str]]) -> None:
    save_json(data_file("lists.json"), {k: v for k, v in lists.items() if v})


def _list_name(text: str) -> str:
    name = re.sub(r"^(?:my|the|our)\b|\blist$", "", text.lower().strip(" .?")).strip()
    return _SAME_LIST.get(name, name)


def _items(text: str) -> list[str]:
    # The AI separates with ";", because "mac and cheese" is one thing
    parts = text.split(";") if ";" in text else re.split(r",\s*(?:and\s+)?|\s+and\s+", text)
    return [p.strip(" .") for p in parts if p.strip(" .")]


def _say(items: list[str]) -> str:
    return " and ".join([", ".join(items[:-1]), items[-1]] if len(items) > 1 else items)


def cmd_list_add(state: JarvisState, args: list[str]) -> str:
    m = _ADD.fullmatch(" ".join(args))
    if not m or not _items(m["items"]):
        return "Tell me what to add and to which list, like: add milk to my shopping list."
    name, lists = _list_name(m["list"]), _lists()
    current = lists.setdefault(name, [])
    have = {i.lower() for i in current}
    new = [i for i in dict.fromkeys(_items(m["items"])) if i.lower() not in have]
    if not new:
        return f"That's already on your {name} list."
    current.extend(new)
    _save_lists(lists)
    return f"Added {_say(new)} to your {name} list."


def cmd_list_show(state: JarvisState, args: list[str]) -> str:
    lists = _lists()
    if not args:
        if not lists:
            return "You don't have any lists."
        return "Your lists: " + _say([f"{n} ({len(i)})" for n, i in lists.items()]) + "."
    name = _list_name(" ".join(args))
    if not lists.get(name):
        return f"There's nothing on your {name} list."
    return f"On your {name} list: {_say(lists[name])}."


def cmd_list_remove(state: JarvisState, args: list[str]) -> str:
    m = _REMOVE.fullmatch(" ".join(args))
    if not m:
        return "Tell me what to remove and from which list, like: remove milk from my shopping list."
    name, lists = _list_name(m["list"]), _lists()
    wanted = {i.lower() for i in _items(m["items"])}
    gone = [i for i in lists.get(name, []) if i.lower() in wanted]
    if not gone:
        return f"I couldn't find that on your {name} list."
    lists[name] = [i for i in lists[name] if i not in gone]
    _save_lists(lists)
    return f"Removed {_say(gone)} from your {name} list."


def cmd_list_clear(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Which list should I clear?"
    name, lists = _list_name(" ".join(args)), _lists()
    if not lists.pop(name, None):
        return f"There's nothing on your {name} list."
    _save_lists(lists)
    return f"Cleared your {name} list."
