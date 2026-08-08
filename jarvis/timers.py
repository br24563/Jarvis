"""Background daemon threads that poll for due timers and reminders and
speak an alert when they fire.
"""
from __future__ import annotations

from .deps import time, datetime, log
from .models import JarvisState
from .tts import TTSEngine
from .commands import _get_reminders, _put_reminders


def _timer_monitor(state: JarvisState, tts: TTSEngine) -> None:
    """Background thread that fires timer alerts."""
    while state.running:
        now = time.time()
        due = []
        with state.timers_lock:
            for timer in state.timers:
                if not timer["fired"] and now >= timer["end"]:
                    timer["fired"] = True
                    due.append(timer)
        # Speak outside the lock — tts.speak() blocks for as long as the
        # clip takes to play, and holding timers_lock that whole time would
        # make cmd_timer_set/list/cancel wait on it unnecessarily.
        for timer in due:
            tid = timer["id"]
            secs = timer["duration"]
            h, rem = divmod(secs, 3600)
            m, s = divmod(rem, 60)
            parts = []
            if h:
                parts.append(f"{h} hour{'s' if h != 1 else ''}")
            if m:
                parts.append(f"{m} minute{'s' if m != 1 else ''}")
            if s and not parts:
                parts.append(f"{s} second{'s' if s != 1 else ''}")
            msg = f"Timer #{tid} is done! {''.join(parts)} have elapsed."
            log.info("TIMER ALERT: %s", msg)
            print(f"\n🔔  {msg}")
            tts.speak(msg)
        time.sleep(0.5)


def _reminder_monitor(state: JarvisState, tts: TTSEngine) -> None:
    """Background thread that fires reminder alerts."""
    while state.running:
        now = datetime.datetime.now()
        due = []
        with state.reminders_lock:
            reminders = _get_reminders(state)
            changed = False
            for r in reminders:
                if not r["fired"]:
                    r_time = datetime.datetime.fromisoformat(r["time"])
                    if now >= r_time:
                        r["fired"] = True
                        changed = True
                        due.append(r)
            if changed:
                _put_reminders(state, reminders)
        # Speak outside the lock — see note in _timer_monitor above.
        for r in due:
            msg = f"Reminder: {r['message']}"
            log.info("REMINDER ALERT: %s", msg)
            print(f"\n🔔  {msg}")
            tts.speak(msg)
        time.sleep(15)  # check every 15 seconds
