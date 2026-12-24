"""Understanding when: "tomorrow at 9", "every weekday at 8am", "in half an
hour", "Friday at two". Returns the moment, any repetition, and the rest of the
text with the time words taken out.
"""
from __future__ import annotations

from typing import NamedTuple

from .deps import datetime, re
from .utils import _NUM, _number_value, parse_spoken_duration, strip_duration

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = "|".join(DAYS)


class When(NamedTuple):
    time: datetime.datetime | None
    repeat: str | None       # "daily", "weekdays", "weekly" or None
    rest: str


def next_time(at: datetime.datetime, repeat: str, now: datetime.datetime) -> datetime.datetime:
    """The first repetition of `at` that is after `now`."""
    step = datetime.timedelta(days=7 if repeat == "weekly" else 1)
    if at <= now:
        at += step * ((now - at) // step)
    while at <= now or (repeat == "weekdays" and at.weekday() >= 5):
        at += step
    return at


def parse_when(text: str, now: datetime.datetime) -> When:
    text = re.sub(r"\s+", " ", text.lower()).strip()

    def take(pattern: str) -> re.Match | None:
        """Find `pattern`, and cut it (with a leading at/on/in) out of the text."""
        nonlocal text
        m = re.search(pattern, text)
        if m:
            text = re.sub(r"\s+", " ", text[:m.start()] + " " + text[m.end():]).strip()
        return m

    # An exact date and time (how the AI expresses any other day)
    m = take(r"(?:\b(?:at|on) )?\b(\d{4}-\d{2}-\d{2})[ t](\d{1,2}:\d{2})\b")
    if m:
        try:
            exact = datetime.datetime.strptime(" ".join(m.groups()), "%Y-%m-%d %H:%M")
        except ValueError:
            return When(None, None, text)
        return When(exact, None, text)

    repeat = None
    weekday = None
    if take(r"\b(?:every|each) weekday\b|\bon weekdays\b"):
        repeat = "weekdays"
    elif take(r"\b(?:every|each) (?:single )?day\b|\bdaily\b"):
        repeat = "daily"
    elif m := take(rf"\b(?:every|each) (?P<day>{_DAY})s?\b|\bon (?P<days>{_DAY})s\b"):
        repeat, weekday = "weekly", DAYS.index(m["day"] or m["days"])
    elif m := take(r"\bevery (?P<part>morning|afternoon|evening|night)\b"):
        repeat = "daily"
        text += {"morning": " in the morning", "afternoon": " in the afternoon"}.get(
            m["part"], " tonight")

    if repeat is None and (m := re.search(r"\bin (?=\d|a|half|quarter|\w+ (?:hour|min|sec)|\w+[ -]\w+ (?:hour|min|sec))", text)):
        tail = text[m.end():]
        seconds, _ = parse_spoken_duration(tail)
        if seconds and re.match(rf"(?:{_NUM}|half|quarter|a quarter)", tail):
            rest = f"{text[:m.start()]} {strip_duration(tail)}"
            return When(now + datetime.timedelta(seconds=seconds), None,
                        re.sub(r"\s+", " ", rest).strip())

    # ── Time of day ──────────────────────────────────────────────────────────
    # Speech recognition writes "2:25 pm" as "225 pm", and "p.m." with stops
    text = re.sub(r"\b([ap])\.m\b\.?", r"\1m", text)
    text = re.sub(r"\b(\d{1,2})(\d{2}) ?(am|pm)\b", r"\1:\2 \3", text)
    hour = minute = None
    exact_half = True        # False if it could be morning or evening
    if m := take(r"(?:\bat )?\b(\d{1,2}):(\d{2})(?: ?(am|pm))?\b"):
        hour, minute, half = int(m[1]), int(m[2]), m[3]
    elif m := take(r"(?:\bat )?\b(\d{1,2}) ?(am|pm)\b"):
        hour, minute, half = int(m[1]), 0, m[2]
    elif m := take(rf"(?:\bat )?\b({_NUM}) ?(?:o'clock )?(am|pm)\b"):
        hour, minute, half = int(_number_value(m[1])), 0, m[2]
    elif m := take(r"(?:\bat )?\b(noon|midday|midnight)\b"):
        hour, minute, half = (0 if m[1] == "midnight" else 12), 0, None
    elif m := take(rf"\bat ({_NUM})(?: o'clock)?(?= |$)"):
        hour, minute, half = int(_number_value(m[1])), 0, None
        exact_half = not 1 <= hour <= 11
    if hour is not None:
        if half and not 1 <= hour <= 12:
            hour = None
        elif half:
            hour = hour % 12 + (12 if half == "pm" else 0)
        if hour is not None and not (0 <= hour <= 23 and 0 <= minute <= 59):
            hour = None
        if hour is None:
            return When(None, repeat, text)

    # ── Part of the day, and which day ───────────────────────────────────────
    part = None
    if m := take(r"\b(?:in the|this) (morning|afternoon|evening)\b|\b(tonight)\b"
                 r"|\bat (night)\b"):
        part = m[1] or m[2] or m[3]
    days = 0
    if m := take(r"\btomorrow(?: (morning|afternoon|evening|night))?\b"):
        days, part = 1, m[1] or part
    elif take(r"\btoday\b"):
        days = 0
    else:
        days = None
    if weekday is None and days is None:
        if m := take(rf"\b(?:on |next |this )*\b({_DAY})(?: (morning|afternoon|evening|night))?\b"):
            weekday, part = DAYS.index(m[1]), m[2] or part

    if hour is None:
        if part is None:
            return When(None, repeat, text)
        hour, minute = {"morning": 9, "afternoon": 14}.get(part, 20), 0
    elif not exact_half and part is not None:
        if part != "morning":
            hour += 12
        exact_half = True

    at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if not exact_half:
        if weekday is not None or days or repeat:
            # "tomorrow at 3" is the afternoon, "tomorrow at 9" the morning
            at += datetime.timedelta(hours=12 if hour < 7 else 0)
        else:
            # The next three o'clock at which people are awake
            while at <= now or at.hour < 6:
                at += datetime.timedelta(hours=12)
    if days:
        return When(at + datetime.timedelta(days=days), repeat, text)
    if weekday is not None:
        at += datetime.timedelta(days=(weekday - at.weekday()) % 7)
        if at <= now:
            at += datetime.timedelta(days=7)
    elif repeat:
        at = next_time(at, repeat, now)
    elif at <= now:
        at += datetime.timedelta(days=1)
    return When(at, repeat, text)
