# Jarvis: understanding and conversation (steps 1 and 2)

Status: approved in conversation, 2026-12-24.

## Why

The owner wants "a fully functioning, super useful voice agent". Listening, the
wake word, speech and 156 commands exist. Understanding does not: of 32 everyday
phrases, 8 matched a command. Jarvis also cannot be interrupted, needs its wake
word before every sentence, and waits for the whole answer before it speaks.

## Goals

1. Anything the instant commands miss goes to an AI model that can use the
   existing commands itself, several in one request.
2. Simple commands stay instant and never touch the network for understanding.
3. Deleting, shutting down, running programs and similar always need a "yes".
4. Saying "stop" or the wake word cuts Jarvis off. Follow-ups need no wake word.
5. Speech starts at the first finished sentence.
6. Without a key or a connection, Jarvis still does what it does today.

## Non-goals (later steps)

Long-term memory, calendar, email, music, smart home, proactive briefings, start
at login, a new speech recogniser or voice, tool use by local models.

## Anti-goals

- An AI action that destroys something without the owner's "yes".
- A key written to `settings.json`, a log or the screen.
- Jarvis reacting to its own voice, or a stale "yes" confirming an old question.

## Approaches

- **A. AI model with the existing commands as its tool, loop on this computer
  (picked).** The commands act on this machine, and the "yes" gate has to be
  enforced in code between the model's request and the action.
- **B. A hosted agent (Managed Agents).** Less loop code, but adds a remote
  session and its delay and cost to every spoken turn, for commands that still
  have to run here.
- **C. More phrases and fuzzier matching.** Free and offline, but never finishes,
  and cannot answer questions or do two things at once.

## Behaviour

**Routing.** Order: pending yes/no, pending follow-up question, closing phrases
("stop", "thanks", "never mind"), exact phrase, instant pattern, AI. With the AI
on, a "starts with" match only counts as instant when the whole remainder is
understood: a timer whose duration parses completely, an app Jarvis knows by
name, a purely numeric sum, `type …`, `press …`. Otherwise "what is the capital
of France" would hit the calculator. With the AI off, matching is as before.

**AI turns.** One tool, `run_command(command, arguments)`, over the command list,
plus `end_conversation` for "that's all" and speech not meant for Jarvis, plus
web search. AI-control commands are not offered to it.

**Confirmation.** The AI can only stage: every command marked dangerous, and also
empty trash, delete note, press, paste, click variants, opening an app Jarvis does not
know by name and opening a "folder" that is not a folder. Always on for the AI,
even if `confirm_dangerous` is off. The question is written by code, names the
target, and is the last thing said. Text typed by the AI has line breaks removed.
A question unanswered when the conversation window closes is dropped.

**History.** Conversation is append-only. A turn that ends any other way than
normally (interrupted, failed, waiting for a yes) is carried forward as plain
text in a new conversation. So is one idle for 10 minutes or over 60,000 tokens.
What instant commands did is passed along, so "make it fifteen" works.

**Failure.** If the AI cannot be reached before it has done anything, the old
matching is tried; if that fails too, Jarvis says why in one sentence.

**Speech.** Sentences are spoken as they complete; the next is prepared while the
current one plays. Markdown and links are not read out.

**Interrupting.** While Jarvis thinks or speaks, it listens for the wake word (by
sound, if that model is installed) and for "stop". A word Jarvis is itself saying
does not count. "Stop" silences; the wake word silences and listens.

**Follow-ups.** 8 seconds after a reply, 15 after a question. 0 turns it off.

## Choices made by the builder

- Model `claude-opus-5-6` at low effort, changeable in settings. It requires
  30-day data retention on the owner's account.
- Automatic fallback to another model when a request is declined.
- Web search on, at most 3 searches per request; a setting turns it off.
- The key is read from the environment or `ant auth login`, never stored.
- `ai_provider`: `auto` (Claude if signed in, else the local model if enabled),
  `claude`, `local`, `off`. "Disable AI" sets `off`.
- `--text` and `--no-wake` stop being remembered between runs; today a single
  `--text` run leaves voice mode off for good.

## Limits

On loud speakers, "stop" can be drowned out by Jarvis's own voice; there is no echo
cancellation. Headphones or the wake-word model help. Real microphones, real
speech and the live AI service must be tried on the owner's computer.
