# Jarvis: memory, day, and sturdiness (steps 3 to 5)

Status: scope approved with the original five-step design; "expand its
capabilities and functionality and sturdiness" asked for on 2026-12-24.
Evidence: every command was run with 20 awkward inputs, plus damaged files,
restarts, no network and failing audio.

## Why

Jarvis should be something to rely on. Today a damaged file silently wipes
notes, reminders or settings; timers vanish on restart; one bad reminder or
audio hiccup ends all future alerts; two commands can freeze it; without
internet it is mute. And it knows nothing about its owner or their day.

## Sturdiness

- **Storage** (`storage.py`): written whole or not at all, previous version
  kept. A damaged file is set aside, the previous version restored, and the
  owner told. Never silently replaced by an empty one.
- **Alerts**: timers survive a restart; anything missed is said at startup; one
  bad entry or failed announcement never stops the rest.
- **Voice without internet**: the computer's own voice takes over.
- **Commands**: nothing freezes; errors are sentences, not library messages.
- **Microphone**: unplugging is announced once, and it recovers when plugged in.
- **Settings**: a wrong value falls back to its default, alone. `--config`
  saves where it loaded.
- One voice Jarvis at a time. Logs older than two weeks are removed.
- Sounds that aren't speech are not turned into "Thank you."

## Capabilities

- **Memory** (`memory.py`): lasting facts, kept on this computer, given to the
  AI at the start of a conversation. "What do you remember", "forget ...".
- **Lists** (`memory.py`): "add milk and eggs to my shopping list".
- **Reminders and timers**: "every weekday at 8", "Friday at 2", "in half an
  hour"; named timers ("ten minutes for the pasta").
- **Calendar** (`agenda.py`): read-only, from the private iCal link that Google,
  Outlook and Apple calendars all offer. "What's on tomorrow", a heads-up before
  meetings.
- **Briefing** (`agenda.py`): on request, or by itself at a set time.
- **Start with the computer**: `--autostart on`.

## Choices

- iCal links rather than account sign-in: one method for every calendar, no app
  registration, and read-only by nature. Cost: Jarvis can't add events, and
  providers can take a while (Google up to hours) to show changes.
- A calendar link is a secret. It is kept in its own private file, not in
  settings, and never shown, logged or sent to the AI.
- The AI needs a "yes" to forget something or clear a list, as for other
  deletions. Removing one list item does not.
- Everything new works by exact phrasing without the AI.

## Not now

Email, messages, music libraries and smart home: each needs the owner's choice
of service and a sign-in. Creating calendar events. Echo cancellation.
