"""Calendar and briefing, on real iCal files. The local time zone is New York;
now is Thursday 24 December 2026, 08:00 there.
"""
from __future__ import annotations

import datetime
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

pytest.importorskip("icalendar")
pytest.importorskip("recurring_ical_events")

import jarvis.agenda as agenda
from jarvis.agenda import CalendarError, HeadsUp, add_calendar, cmd_calendar, cmd_next_event

ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:standup
DTSTART;TZID=America/New_York:20261201T090000
DTEND;TZID=America/New_York:20261201T091500
RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR
EXDATE;TZID=America/New_York:20261225T090000
SUMMARY:Standup
LOCATION:https://zoom.example/j/123?pwd=x
END:VEVENT
BEGIN:VEVENT
UID:standup
RECURRENCE-ID;TZID=America/New_York:20261228T090000
DTSTART;TZID=America/New_York:20261228T110000
DTEND;TZID=America/New_York:20261228T111500
SUMMARY:Standup (moved)
END:VEVENT
BEGIN:VEVENT
UID:dentist
DTSTART:20261224T190000Z
DTEND:20261224T200000Z
SUMMARY:Dentist
LOCATION:12 Main St\\nSpringfield
END:VEVENT
BEGIN:VEVENT
UID:xmas
DTSTART;VALUE=DATE:20261225
DTEND;VALUE=DATE:20261226
SUMMARY:Christmas
END:VEVENT
BEGIN:VEVENT
UID:gone
DTSTART:20261224T210000Z
DTEND:20261224T220000Z
SUMMARY:Cancelled thing
STATUS:CANCELLED
END:VEVENT
END:VCALENDAR
"""


@pytest.fixture(autouse=True)
def new_york(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("needs tzset")
    old = os.environ.get("TZ")
    os.environ["TZ"] = "America/New_York"
    time.tzset()
    agenda._calendars.clear()
    yield
    os.environ.pop("TZ") if old is None else os.environ.update(TZ=old)
    time.tzset()


@pytest.fixture()
def at(monkeypatch):
    def set_clock(*when):
        monkeypatch.setattr(agenda, "_now", lambda: datetime.datetime(*when))
    set_clock(2026, 12, 24, 8, 0)
    return set_clock


@pytest.fixture()
def calendar(tmp_path, at):
    f = tmp_path / "cal.ics"
    f.write_text(ICS.replace("\n", "\r\n"))
    add_calendar(str(f))
    return f


def test_today(state, calendar):
    assert cmd_calendar(state, ["today"]) == (
        "You have 2 things today:\n"
        "  9 AM: Standup, until 9:15 AM.\n"
        "  2 PM: Dentist, at 12 Main St, until 3 PM.")


def test_other_days(state, calendar):
    assert cmd_calendar(state, ["tomorrow"]) == "You have 1 thing tomorrow:\n  All day: Christmas."
    assert "11 AM: Standup (moved)" in cmd_calendar(state, ["monday"])
    assert cmd_calendar(state, ["2026-12-27"]) == "There's nothing on your calendar on Sunday 27 December."
    week = cmd_calendar(state, ["next", "week"])
    assert "Monday, 11 AM" in week and "Friday, 9 AM" in week and "Christmas" not in week
    assert "I can look at" in cmd_calendar(state, ["yesteryear"])


def test_next_event(state, calendar, at):
    assert cmd_next_event(state, []) == "In 1 hour: 9 AM: Standup, until 9:15 AM."
    at(2026, 12, 24, 16, 0)
    assert "on Monday" in cmd_next_event(state, [])


def test_heads_up_once_per_meeting(state, calendar, at):
    check = HeadsUp(state)
    assert check() == []
    at(2026, 12, 24, 8, 51)
    assert check() == ["In 9 minutes: Standup."]
    at(2026, 12, 24, 8, 55)
    assert check() == []
    at(2026, 12, 24, 13, 50)
    assert check() == ["In 10 minutes: Dentist, at 12 Main St."]
    state.settings.meeting_heads_up_minutes = 0
    assert HeadsUp(state)() == []


def test_no_calendar(state, at):
    assert "--add-calendar" in cmd_calendar(state, [])
    assert HeadsUp(state)() == []


class Web:
    def __init__(self):
        self.status, self.body, self.hits = 200, ICS.encode(), 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.hits += 1
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(outer.body)
        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/private-SECRET/basic.ics"


@pytest.fixture()
def web():
    w = Web()
    yield w
    w.server.shutdown()
    w.server.server_close()


def test_an_outage_uses_the_last_copy_and_the_address_stays_secret(
        state, at, web, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    add_calendar(web.url)
    assert "Dentist" in cmd_calendar(state, [])
    hits = web.hits
    cmd_calendar(state, [])
    assert web.hits == hits, "not downloaded for every question"
    web.status = 500
    clock = time.monotonic
    monkeypatch.setattr(agenda.time, "monotonic", lambda: clock() + 3600)
    assert "Dentist" in cmd_calendar(state, [])
    assert web.hits > hits
    agenda._calendars.clear()
    assert cmd_calendar(state, []) == "I can't reach your calendar right now."
    ours = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("jarvis"))
    assert "SECRET" not in ours


@pytest.mark.parametrize("status,body,message", [
    (404, b"", "no longer works"), (200, b"<html>Sign in</html>", "doesn't lead to a calendar"),
    (200, b"", "doesn't lead to a calendar"), (503, b"", "can't reach"),
])
def test_bad_address_is_refused_and_not_kept(state, at, web, status, body, message):
    web.status, web.body = status, body
    with pytest.raises(CalendarError, match=message) as e:
        add_calendar(web.url)
    assert "SECRET" not in str(e.value)
    assert "--add-calendar" in cmd_calendar(state, [])


def test_plain_http_is_refused(at):
    with pytest.raises(CalendarError, match="https"):
        add_calendar("http://example.com/secret.ics")


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_the_address_file_is_private(calendar):
    from jarvis.storage import data_file
    assert data_file("calendars.json").stat().st_mode & 0o077 == 0


def test_the_address_is_not_a_setting(state, calendar):
    from jarvis.commands import cmd_show_settings
    assert "cal.ics" not in cmd_show_settings(state, [])


@pytest.fixture()
def weather(monkeypatch):
    monkeypatch.setattr(agenda, "cmd_weather_now",
                        lambda s, a: "Weather in Boston, USA: Sunny. Temperature 40°F (4°C).")


def test_briefing(state, calendar, weather, monkeypatch):
    monkeypatch.setattr(agenda, "upcoming_reminders", lambda s: [
        {"time": "2026-12-24T17:00:00", "message": "call mom"},
        {"time": "2026-12-25T17:00:00", "message": "tomorrow's"}])
    said = agenda.briefing(state)
    assert said.startswith("Good morning. It's Thursday 24 December, 8 AM.")
    for part in ("Sunny", "Standup", "5 PM, call mom"):
        assert part in said
    assert "tomorrow's" not in said


def test_briefing_without_internet_or_calendar(state, at, monkeypatch):
    monkeypatch.setattr(agenda, "cmd_weather_now", lambda s, a: "Could not fetch weather: x")
    said = agenda.briefing(state)
    assert "Could not" not in said and "--add-calendar" not in said


def test_scheduled_briefing_happens_once_a_day(state, at, weather):
    s = state.settings
    assert agenda.scheduled_briefing(state) == []
    s.briefing_time = "8:30"
    assert agenda.scheduled_briefing(state) == []
    at(2026, 12, 24, 8, 45)
    assert len(agenda.scheduled_briefing(state)) == 1
    assert agenda.scheduled_briefing(state) == []
    at(2026, 12, 25, 15, 0)
    assert agenda.scheduled_briefing(state) == [], "too late to be useful"
    at(2026, 12, 26, 8, 30)
    s.briefing_weekdays_only = True
    assert agenda.scheduled_briefing(state) == []
    s.briefing_weekdays_only = False
    assert len(agenda.scheduled_briefing(state)) == 1


@pytest.mark.parametrize("bad", ["8", "25:00", "soon", "8:75"])
def test_nonsense_briefing_time_is_harmless(state, at, bad):
    state.settings.briefing_time = bad
    assert agenda.scheduled_briefing(state) == []
