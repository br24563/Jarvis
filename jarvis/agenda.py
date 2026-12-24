"""The user's day: calendars (read-only), meeting reminders, the daily briefing.

Calendars come from the private iCal address that Google, Outlook and Apple
calendars offer. Whoever has that address can read the calendar, so it is kept
in its own private file and must never be spoken, logged or shown to the AI.
That is why errors here are logged by type only: their text contains it.
"""
from __future__ import annotations

from typing import NamedTuple

from .commands import cmd_weather_now, upcoming_reminders
from .deps import Any, _try_import_optional, datetime, log, pathlib, re, requests, threading, time
from .models import JarvisState
from .storage import data_file, load_json, save_json
from .utils import spoken_duration
from .when import DAYS

icalendar = _try_import_optional("icalendar")
recurring_ical_events = _try_import_optional("recurring_ical_events")

REFRESH = 10 * 60          # seconds between downloads
RETRY = 60                 # after a failed one
MAX_BYTES = 20_000_000
NOT_CONNECTED = ("No calendar is connected yet. Run Jarvis once with "
                 "--add-calendar to connect one.")


class CalendarError(Exception):
    """str() is a sentence for the user and never contains the address."""


class Event(NamedTuple):
    start: datetime.datetime       # local time
    end: datetime.datetime
    all_day: bool
    title: str
    place: str


def _now() -> datetime.datetime:
    return datetime.datetime.now()


# ── Calendars ────────────────────────────────────────────────────────────────

def _local(value: datetime.date | datetime.datetime) -> datetime.datetime:
    if not isinstance(value, datetime.datetime):
        return datetime.datetime.combine(value, datetime.time())
    return value.astimezone().replace(tzinfo=None) if value.tzinfo else value


def _download(source: str) -> bytes:
    if not re.match(r"(?i)(?:https?|webcal)://", source):
        try:
            return pathlib.Path(source).expanduser().read_bytes()
        except OSError as exc:
            raise CalendarError("I can't open that calendar file.") from exc
    url = re.sub(r"(?i)^webcal://", "https://", source)
    if re.match(r"(?i)http://(?!127\.0\.0\.1[:/]|localhost[:/])", url):
        raise CalendarError("That address isn't secure. It has to start with https.")
    try:
        with requests.get(url, timeout=15, stream=True) as r:
            if r.status_code in (401, 403, 404, 410):
                raise CalendarError("The calendar address no longer works. "
                                    "Connect the calendar again with a new one.")
            r.raise_for_status()
            data = b""
            for chunk in r.iter_content(65536):
                data += chunk
                if len(data) > MAX_BYTES:
                    raise CalendarError("That calendar is too big for me.")
            return data
    except requests.exceptions.RequestException as exc:
        raise CalendarError("I can't reach your calendar right now.") from exc


def _parse(data: bytes) -> Any:
    if icalendar is None or recurring_ical_events is None:
        raise CalendarError("Calendar support isn't installed. "
                            "Run pip install -r requirements.txt.")
    try:
        cal = icalendar.Calendar.from_ical(data)
        if cal.name != "VCALENDAR":
            raise ValueError("not a calendar")
        return recurring_ical_events.of(cal, skip_bad_series=True)
    except Exception as exc:
        raise CalendarError("That address doesn't lead to a calendar.") from exc


class _Calendar:
    def __init__(self, source: str) -> None:
        self.source = source
        self._lock = threading.Lock()
        self._query: Any = None
        self._next_try = 0.0
        self._error: CalendarError | None = None

    def events(self, start: datetime.datetime, end: datetime.datetime) -> list[Event]:
        with self._lock:
            if time.monotonic() >= self._next_try:
                try:
                    self._query = _parse(_download(self.source))
                    self._error, self._next_try = None, time.monotonic() + REFRESH
                except CalendarError as exc:
                    log.warning("Calendar refresh failed (%s)", type(exc.__cause__).__name__)
                    self._error, self._next_try = exc, time.monotonic() + RETRY
            if self._query is None:
                raise self._error or CalendarError("I can't read your calendar.")
            # A copy that is a bit old beats no answer
            found = self._query.between(start.astimezone(), end.astimezone())
        out = []
        for item in found:
            if str(item.get("STATUS", "")).upper() == "CANCELLED" or "DTSTART" not in item:
                continue
            first = item["DTSTART"].dt
            all_day = not isinstance(first, datetime.datetime)
            last = item["DTEND"].dt if "DTEND" in item else first
            place = re.sub(r"https?://\S+", "", str(item.get("LOCATION", ""))).strip(" ,;\n")
            event = Event(_local(first), _local(last), all_day,
                          str(item.get("SUMMARY", "")).strip() or "Untitled event",
                          place.split("\n")[0][:80])
            # The library compares in UTC; all-day events need local days
            if event.start < end and max(event.end, event.start + datetime.timedelta(seconds=1)) > start:
                out.append(event)
        return out


_calendars: dict[str, _Calendar] = {}
_calendars_lock = threading.Lock()


def _sources() -> list[str]:
    return [s for s in load_json(data_file("calendars.json"), [], "calendar connections")
            if isinstance(s, str)]


def add_calendar(source: str) -> int:
    """Check that `source` works, then keep it. Returns the events of the next 30 days."""
    source = source.strip().strip("\"'")
    now = _now()
    n = len(_Calendar(source).events(now, now + datetime.timedelta(days=30)))
    sources = _sources()
    if source not in sources:
        save_json(data_file("calendars.json"), [*sources, source], private=True)
    return n


def remove_calendars() -> int:
    n = len(_sources())
    for name in ("calendars.json", "calendars.json.bak"):
        data_file(name).unlink(missing_ok=True)
    return n


def events_between(start: datetime.datetime, end: datetime.datetime) -> list[Event]:
    """Raises CalendarError if there is no calendar or none can be read."""
    sources = _sources()
    if not sources:
        raise CalendarError(NOT_CONNECTED)
    found: set[Event] = set()
    errors = []
    for source in sources:
        with _calendars_lock:
            calendar = _calendars.setdefault(source, _Calendar(source))
        try:
            found.update(calendar.events(start, end))
        except CalendarError as exc:
            errors.append(exc)
    if len(errors) == len(sources):
        raise errors[0]
    return sorted(found, key=lambda e: (e.start, not e.all_day, e.title))


# ── Saying it ────────────────────────────────────────────────────────────────

def _clock(t: datetime.datetime) -> str:
    return f"{t:%I:%M %p}".lstrip("0").replace(":00", "")


def _say_event(e: Event) -> str:
    where = f", at {e.place}" if e.place else ""
    if e.all_day:
        return f"All day: {e.title}{where}."
    return f"{_clock(e.start)}: {e.title}{where}, until {_clock(e.end)}."


def _range(text: str, now: datetime.datetime) -> tuple[datetime.datetime, datetime.datetime, str] | None:
    """Which days are meant, and what to call them."""
    text = re.sub(r"^(?:calendar|schedule|agenda|on|for|my|the)\b\s*", "", text.lower().strip(" ?."))
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    day = datetime.timedelta(days=1)
    monday = today - today.weekday() * day
    if text in ("", "today", "for today", "tonight"):
        return today, today + day, "today"
    if text == "tomorrow":
        return today + day, today + 2 * day, "tomorrow"
    if text in ("this week", "the week", "week"):
        return today, monday + 7 * day, "in the rest of this week"
    if text == "next week":
        return monday + 7 * day, monday + 14 * day, "next week"
    if text in ("this weekend", "the weekend", "weekend"):
        return max(today, monday + 5 * day), monday + 7 * day, "this weekend"
    if m := re.fullmatch(rf"(?:next |this )?({'|'.join(DAYS)})", text):
        start = today + ((DAYS.index(m[1]) - today.weekday()) % 7) * day
        return start, start + day, f"on {start:%A}"
    try:
        start = datetime.datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
    return start, start + day, f"on {start:%A} {start.day} {start:%B}"


def names_days(text: str) -> bool:
    """True if `text` is nothing but days Jarvis can look up."""
    return bool(text) and _range(text, _now()) is not None


def cmd_calendar(state: JarvisState, args: list[str]) -> str:
    now = _now()
    text = " ".join(args)
    if text.lower() in ("next", "next event", "next meeting"):
        return cmd_next_event(state, [])
    days = _range(text, now)
    if days is None:
        return ('I can look at today, tomorrow, a weekday, this week, next week, '
                'or a date like 2027-01-31.')
    start, end, called = days
    try:
        events = events_between(start, end)
    except CalendarError as exc:
        return str(exc)
    if not events:
        return f"There's nothing on your calendar {called}."
    lines = [f"You have {len(events)} thing{'s' if len(events) != 1 else ''} {called}:"]
    several_days = end - start > datetime.timedelta(days=1)
    for e in events:
        day = f"{max(e.start, start):%A}, " if several_days else ""
        lines.append(f"  {day}{_say_event(e)}")
    return "\n".join(lines)


def cmd_next_event(state: JarvisState, args: list[str]) -> str:
    now = _now()
    try:
        coming = [e for e in events_between(now, now + datetime.timedelta(days=14))
                  if not e.all_day and e.start > now]
    except CalendarError as exc:
        return str(exc)
    if not coming:
        return "Nothing is coming up in the next two weeks."
    e = coming[0]
    wait = e.start - now
    if wait < datetime.timedelta(hours=12):
        return f"In {spoken_duration(max(60, wait.total_seconds() // 60 * 60))}: {_say_event(e)}"
    return f"Your next event is on {e.start:%A}. {_say_event(e)}"


# ── Speaking up unasked ──────────────────────────────────────────────────────

class HeadsUp:
    """Announces each meeting once, shortly before it starts."""

    def __init__(self, state: JarvisState) -> None:
        self.state = state
        self._told: set[tuple[datetime.datetime, str]] = set()

    def __call__(self) -> list[str]:
        ahead = self.state.settings.meeting_heads_up_minutes
        if ahead <= 0 or not _sources():
            return []
        now = _now()
        try:
            events = events_between(now, now + datetime.timedelta(minutes=ahead, seconds=30))
        except CalendarError:
            return []       # already logged; the next check may work
        messages = []
        for e in events:
            key = (e.start, e.title)
            if e.all_day or e.start <= now or key in self._told:
                continue
            self._told.add(key)
            minutes = max(1, round((e.start - now).total_seconds() / 60))
            where = f", at {e.place}" if e.place else ""
            messages.append(f"In {spoken_duration(minutes * 60)}: {e.title}{where}.")
        self._told = {k for k in self._told if k[0] > now}
        return messages


def briefing(state: JarvisState) -> str:
    now = _now()
    greeting = ("Good morning" if now.hour < 12 else
                "Good afternoon" if now.hour < 18 else "Good evening")
    parts = [f"{greeting}. It's {now:%A} {now.day} {now:%B}, {_clock(now)}."]

    weather = cmd_weather_now(state, [])
    if weather.startswith("Weather in"):
        parts.append(weather)

    if _sources():
        parts.append(cmd_calendar(state, ["today"]))

    tonight = now.replace(hour=23, minute=59, second=59)
    today = [r for r in upcoming_reminders(state)
             if datetime.datetime.fromisoformat(r["time"]) <= tonight]
    if today:
        said = "; ".join(f"{_clock(datetime.datetime.fromisoformat(r['time']))}, {r['message']}"
                         for r in today)
        parts.append(f"Reminders: {said}.")
    elif not _sources():
        parts.append("You have no reminders for today.")
    return "\n".join(parts)


def cmd_briefing(state: JarvisState, args: list[str]) -> str:
    return briefing(state)


def scheduled_briefing(state: JarvisState) -> list[str]:
    """The daily briefing, once, within two hours of the time it is set for."""
    cfg = state.settings
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", cfg.briefing_time.strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        return []
    now = _now()
    due = now.replace(hour=int(m[1]), minute=int(m[2]), second=0, microsecond=0)
    if not due <= now < due + datetime.timedelta(hours=2):
        return []
    if cfg.briefing_weekdays_only and now.weekday() >= 5:
        return []
    today = now.date().isoformat()
    if load_json(data_file("briefing.json"), {}, "briefing record").get("last") == today:
        return []
    save_json(data_file("briefing.json"), {"last": today})
    return [briefing(state)]
