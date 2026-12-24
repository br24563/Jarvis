"""Background threads that say things at the right moment: timers, reminders,
and whatever else is registered with `watch`.

Nothing here may ever stop: a failed announcement or a bad entry is logged, and
the next check goes ahead.
"""
from __future__ import annotations

from .commands import (
    _get_reminders, _put_reminders, _save_timers, _spoken_day, timer_name,
)
from .deps import Any, Callable, datetime, log, threading, time
from .models import JarvisState
from .utils import spoken_duration
from .when import next_time

LATE = 120      # seconds after which an alert is said to be late


def due_timers(state: JarvisState) -> list[str]:
    now = time.time()
    with state.timers_lock:
        due = [t for t in state.timers if not t["fired"] and now >= t["end"]]
        for t in due:
            t["fired"] = True
        if due:
            _save_timers(state)
    messages = []
    for t in due:
        late = now - t["end"]
        if late > LATE:
            messages.append(f"Your {timer_name(t)} finished {spoken_duration(late)} ago, "
                            "while I was off.")
        else:
            messages.append(f"Your {timer_name(t)} is done!")
    return messages


def due_reminders(state: JarvisState) -> list[str]:
    now = datetime.datetime.now()
    messages = []
    with state.reminders_lock:
        reminders = _get_reminders(state)
        for r in reminders:
            if r["fired"]:
                continue
            at = datetime.datetime.fromisoformat(r["time"])
            if now < at:
                continue
            if r.get("repeat"):
                r["time"] = next_time(at, r["repeat"], now).isoformat()
            else:
                r["fired"] = True
            if (now - at).total_seconds() > LATE:
                messages.append(f"You missed a reminder from {at:%I:%M %p}"
                                f"{_spoken_day(at)}: {r['message']}")
            else:
                messages.append(f"Reminder: {r['message']}")
        if messages:
            _put_reminders(state, reminders)
    return messages


def watch(
    state: JarvisState, tts: Any, name: str, check: Callable[[], list[str]], every: float,
) -> threading.Thread:
    """Run `check` every `every` seconds and say whatever it returns."""
    def loop() -> None:
        failed = False
        while state.running:
            try:
                messages = check()
                failed = False
            except Exception as exc:
                if not failed:      # once, not every few seconds for hours
                    log.exception("Checking %s failed: %s", name, exc)
                failed, messages = True, []
            for message in messages:
                log.info("ALERT (%s): %s", name, message)
                print(f"\n🔔  {message}")
                try:
                    tts.speak(message)
                except Exception as exc:
                    log.error("Could not say an alert: %s", exc)
            time.sleep(every)

    thread = threading.Thread(target=loop, name=name, daemon=True)
    thread.start()
    return thread
