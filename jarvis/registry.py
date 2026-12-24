"""Wires every command implementation in :mod:`jarvis.commands` up to
its trigger phrase(s) in a fresh :class:`~jarvis.models.JarvisState`.
"""
from __future__ import annotations

from .deps import Any, log
from .models import Command, JarvisState
from .commands import *  # noqa: F401,F403 -- brings every cmd_* handler into scope
from .agenda import cmd_briefing, cmd_calendar, cmd_next_event
from .memory import (
    cmd_forget, cmd_forget_everything, cmd_list_add, cmd_list_clear, cmd_list_remove,
    cmd_list_show, cmd_memories, cmd_remember, describe_forget,
)


def register_all_commands(state: JarvisState) -> None:
    """
    Register every command with the state.  Order within a category is
    alphabetical by name. The registration order does NOT affect dispatch
    priority (that is determined purely by tier and trigger specificity).
    """

    def reg(**kwargs: Any) -> None:
        cmd = Command(**kwargs)
        state.register(cmd)

    # ── Time & Date ───────────────────────────────────────────────────────────
    reg(name="time", handler=cmd_time,
        aliases=("what time is it", "current time", "tell me the time"),
        category="time", description="Report the current time.")

    reg(name="date", handler=cmd_date,
        aliases=("what's the date", "today's date", "what day is it"),
        category="time", description="Report today's date.")

    reg(name="datetime", handler=cmd_datetime,
        aliases=("date and time",),
        category="time", description="Report both date and time.")

    # ── Greetings ─────────────────────────────────────────────────────────────
    reg(name="hello", handler=cmd_hello,
        aliases=("hi", "hey", "good morning", "good afternoon", "good evening"),
        category="greeting")

    reg(name="who are you", handler=cmd_who_are_you,
        aliases=("what are you", "introduce yourself"),
        category="greeting")

    reg(name="goodbye", handler=cmd_goodbye,
        aliases=("bye", "exit", "quit", "shut down jarvis", "stop listening"),
        category="greeting")

    # ── Help ──────────────────────────────────────────────────────────────────
    reg(name="help", handler=cmd_help,
        aliases=("commands", "what can you do"),
        prefix=("help",),
        category="meta", description="List commands or get help on a specific command.")

    # ── System info ───────────────────────────────────────────────────────────
    reg(name="system info", handler=cmd_sysinfo,
        aliases=("sysinfo", "system status", "system health"),
        category="system")

    reg(name="cpu", handler=cmd_cpu,
        aliases=("processor", "cpu usage", "cpu load"),
        category="system")

    reg(name="memory", handler=cmd_memory,
        aliases=("ram", "ram usage", "memory usage"),
        category="system")

    reg(name="disk", handler=cmd_disk,
        aliases=("disk space", "storage", "storage usage", "disk usage"),
        category="system")

    reg(name="battery", handler=cmd_battery,
        aliases=("battery level", "battery status", "how much battery"),
        category="system")

    reg(name="network info", handler=cmd_network_info,
        aliases=("ip address", "my ip", "network status"),
        category="system")

    reg(name="processes", handler=cmd_processes,
        aliases=("running processes", "top processes", "task list"),
        category="system")

    reg(name="kill process", handler=cmd_kill_process,
        prefix=("kill process", "end process", "terminate process"),
        category="system", dangerous=True,
        description="Kill a process by name. Example: kill process notepad")

    # ── App control ───────────────────────────────────────────────────────────
    reg(name="open app", handler=cmd_open_app,
        prefix=("open", "launch", "start", "run"),
        category="apps",
        description="Open an application. Example: open notepad")

    reg(name="close window", handler=cmd_close_window,
        aliases=("close this window", "close current window"),
        category="apps")

    reg(name="minimize", handler=cmd_minimize_window,
        aliases=("minimise", "minimize window", "minimise window"),
        category="apps")

    reg(name="maximize", handler=cmd_maximize_window,
        aliases=("maximise", "maximize window", "maximise window", "full screen"),
        category="apps")

    reg(name="switch window", handler=cmd_switch_window,
        aliases=("alt tab", "next window", "switch app"),
        category="apps")

    reg(name="show desktop", handler=cmd_show_desktop,
        aliases=("desktop", "windows d"),
        category="apps")

    reg(name="lock", handler=cmd_lock,
        aliases=("lock computer", "lock screen", "lock workstation"),
        category="system")

    reg(name="sleep", handler=cmd_sleep,
        aliases=("sleep computer", "hibernate"),
        category="system", dangerous=True)

    reg(name="restart", handler=cmd_restart,
        aliases=("reboot", "restart computer"),
        category="system", dangerous=True)

    reg(name="cancel restart", handler=cmd_cancel_restart,
        aliases=("abort restart",),
        category="system")

    reg(name="shutdown", handler=cmd_shutdown,
        aliases=("shut down", "power off", "turn off computer"),
        category="system", dangerous=True)

    reg(name="cancel shutdown", handler=cmd_cancel_shutdown,
        aliases=("abort shutdown",),
        category="system")

    # ── Web & Search ──────────────────────────────────────────────────────────
    reg(name="search", handler=cmd_search_web,
        aliases=("google",),
        prefix=("search for", "search", "google", "look up", "find on google"),
        category="web",
        description="Search Google. Example: search Python tutorials")

    reg(name="youtube", handler=cmd_youtube,
        prefix=("youtube", "search youtube for", "play on youtube"),
        category="web")

    reg(name="open url", handler=cmd_open_url,
        prefix=("open url", "go to", "navigate to", "visit"),
        category="web")

    reg(name="wikipedia", handler=cmd_wikipedia,
        prefix=("wikipedia", "wiki"),
        category="web")

    reg(name="maps", handler=cmd_maps,
        prefix=("maps", "directions to", "navigate to", "show me"),
        category="web")

    reg(name="translate", handler=cmd_translate,
        prefix=("translate",),
        category="web")

    reg(name="news", handler=cmd_news,
        aliases=("headlines",),
        prefix=("news", "news about"),
        category="web")

    # ── Clipboard ─────────────────────────────────────────────────────────────
    reg(name="read clipboard", handler=cmd_clipboard_read,
        aliases=("clipboard", "what's in my clipboard", "paste contents"),
        category="clipboard")

    reg(name="copy to clipboard", handler=cmd_clipboard_copy,
        prefix=("copy to clipboard",),
        category="clipboard")

    reg(name="clear clipboard", handler=cmd_clipboard_clear,
        aliases=("empty clipboard",),
        category="clipboard")

    reg(name="clipboard history", handler=cmd_clipboard_history,
        aliases=("show clipboard history",),
        category="clipboard")

    reg(name="paste", handler=cmd_paste,
        aliases=("paste that",),
        category="clipboard")

    # ── Keyboard / Mouse ──────────────────────────────────────────────────────
    reg(name="type", handler=cmd_type_text,
        prefix=("type", "type out", "write"),
        category="keyboard")

    reg(name="press", handler=cmd_press_key,
        prefix=("press", "hit key", "press key"),
        category="keyboard")

    reg(name="screenshot", handler=cmd_screenshot,
        aliases=("take screenshot", "capture screen", "snip"),
        category="keyboard")

    reg(name="scroll down", handler=lambda s, a: cmd_scroll(s, ["down", *a]),
        aliases=("scroll",),
        category="keyboard")

    reg(name="scroll up", handler=lambda s, a: cmd_scroll(s, ["up", *a]),
        category="keyboard")

    reg(name="click", handler=cmd_click,
        aliases=("left click",),
        category="keyboard")

    reg(name="right click", handler=lambda s, a: cmd_click(s, ["right"]),
        category="keyboard")

    reg(name="double click", handler=cmd_double_click,
        category="keyboard")

    reg(name="undo", handler=cmd_undo,
        aliases=("ctrl z",),
        category="keyboard")

    reg(name="redo", handler=cmd_redo,
        aliases=("ctrl y",),
        category="keyboard")

    reg(name="select all", handler=cmd_select_all,
        aliases=("ctrl a",),
        category="keyboard")

    reg(name="copy", handler=cmd_copy,
        aliases=("ctrl c",),
        category="keyboard")

    reg(name="cut", handler=cmd_cut,
        aliases=("ctrl x",),
        category="keyboard")

    reg(name="save", handler=cmd_save,
        aliases=("save file", "ctrl s"),
        category="keyboard")

    reg(name="find", handler=cmd_find,
        aliases=("ctrl f", "open find", "search in page"),
        category="keyboard")

    # ── Volume & Media ────────────────────────────────────────────────────────
    reg(name="volume up", handler=cmd_volume_up,
        aliases=("louder", "increase volume", "turn up"),
        prefix=("volume up",),
        category="media")

    reg(name="volume down", handler=cmd_volume_down,
        aliases=("quieter", "decrease volume", "turn down"),
        prefix=("volume down",),
        category="media")

    reg(name="mute", handler=cmd_mute,
        aliases=("silence", "toggle mute"),
        category="media")

    reg(name="mute jarvis", handler=cmd_mute_jarvis,
        aliases=("silence yourself", "stop speaking"),
        category="media",
        description="Mutes Jarvis's voice (I'll still process commands).")

    reg(name="unmute jarvis", handler=cmd_unmute_jarvis,
        aliases=("speak again", "unmute yourself"),
        category="media")

    reg(name="play", handler=cmd_play_pause,
        aliases=("pause", "play pause", "resume"),
        category="media")

    reg(name="next track", handler=cmd_next_track,
        aliases=("next song", "skip track"),
        category="media")

    reg(name="previous track", handler=cmd_prev_track,
        aliases=("previous song", "back track", "last track"),
        category="media")

    reg(name="stop media", handler=cmd_stop_media,
        aliases=("stop music",),
        category="media")

    # ── Files & Folders ───────────────────────────────────────────────────────
    reg(name="open folder", handler=cmd_open_folder,
        prefix=("open folder", "browse", "show folder", "open directory"),
        aliases=("home folder",),
        category="files")

    reg(name="create folder", handler=cmd_create_folder,
        prefix=("create folder", "make folder", "new folder", "mkdir"),
        category="files")

    reg(name="delete", handler=cmd_delete_file,
        prefix=("delete file", "remove file", "delete"),
        category="files", dangerous=True)

    reg(name="list files", handler=cmd_list_files,
        aliases=("dir", "ls", "list directory"),
        prefix=("list files in", "show files in"),
        category="files")

    reg(name="find file", handler=cmd_find_file,
        prefix=("find file", "search file", "locate file", "where is"),
        category="files")

    reg(name="empty trash", handler=cmd_empty_trash,
        aliases=("empty recycle bin", "clear trash"),
        category="files")

    # ── Timers & Stopwatch ────────────────────────────────────────────────────
    reg(name="set timer", handler=cmd_timer_set,
        prefix=("set timer", "set a timer", "timer for", "start timer"),
        category="timer")

    reg(name="list timers", handler=cmd_timer_list,
        aliases=("show timers", "active timers", "how long is left", "my timers",
                 "how long is left on my timer"),
        category="timer")

    reg(name="cancel timer", handler=cmd_timer_cancel,
        prefix=("cancel timer", "stop timer"),
        aliases=("cancel all timers",),
        category="timer")

    reg(name="start stopwatch", handler=cmd_stopwatch_start,
        aliases=("stopwatch",),
        category="timer")

    reg(name="stop stopwatch", handler=cmd_stopwatch_stop,
        aliases=("stopwatch stop",),
        category="timer")

    reg(name="read stopwatch", handler=cmd_stopwatch_read,
        aliases=("stopwatch time", "elapsed time"),
        category="timer")

    # ── Math & Conversion ─────────────────────────────────────────────────────
    reg(name="calculate", handler=cmd_calculate,
        aliases=("compute", "math", "evaluate"),
        prefix=("calculate", "compute", "what is", "evaluate"),
        category="math")

    reg(name="convert", handler=cmd_convert,
        prefix=("convert",),
        category="math")

    # ── Notes ─────────────────────────────────────────────────────────────────
    reg(name="note", handler=cmd_take_note,
        prefix=("note", "take note", "take a note", "make a note", "write down", "jot down"),
        category="notes")

    reg(name="read notes", handler=cmd_read_notes,
        aliases=("show notes", "list notes", "my notes"),
        category="notes")

    reg(name="delete note", handler=cmd_delete_note,
        prefix=("delete note", "remove note"),
        category="notes", describe=describe_delete_note)

    reg(name="clear notes", handler=cmd_clear_notes,
        aliases=("delete all notes",),
        category="notes", dangerous=True)

    # ── Memory ────────────────────────────────────────────────────────────────
    reg(name="remember", handler=cmd_remember,
        prefix=("remember", "remember that", "don't forget"),
        category="memory", description="Keep a lasting fact about the user.")

    reg(name="what do you remember", handler=cmd_memories,
        aliases=("what do you know about me", "my memories", "list memories"),
        category="memory")

    reg(name="forget", handler=cmd_forget,
        prefix=("forget", "forget that", "forget about"),
        category="memory", describe=describe_forget)

    reg(name="forget everything", handler=cmd_forget_everything,
        aliases=("forget everything about me", "clear your memory"),
        category="memory", dangerous=True)

    # ── Lists ─────────────────────────────────────────────────────────────────
    reg(name="add to list", handler=cmd_list_add, prefix=("add",),
        category="lists", description="Example: add milk and eggs to my shopping list")

    reg(name="read list", handler=cmd_list_show,
        aliases=("my lists", "what lists do i have"),
        prefix=("read list", "what's on my", "what is on my"),
        category="lists")

    reg(name="remove from list", handler=cmd_list_remove,
        prefix=("remove",), category="lists")

    reg(name="clear list", handler=cmd_list_clear,
        prefix=("clear list", "clear my", "empty my"), category="lists", dangerous=True)

    # ── The day ───────────────────────────────────────────────────────────────
    reg(name="calendar", handler=cmd_calendar,
        aliases=("my calendar", "my schedule", "what's on today", "what's on my calendar"),
        prefix=("calendar", "what's on my calendar", "what is on my calendar",
                "what's on", "schedule for", "agenda for"),
        category="day", description="What's on the user's calendar.")

    reg(name="next event", handler=cmd_next_event,
        aliases=("next meeting", "what's next", "when is my next meeting"),
        category="day")

    reg(name="briefing", handler=cmd_briefing,
        aliases=("brief me", "daily briefing", "my briefing", "give me my briefing",
                 "what does my day look like", "how does my day look"),
        category="day", description="Date, weather, calendar and reminders for today.")

    # ── Jarvis meta ───────────────────────────────────────────────────────────
    reg(name="set volume", handler=cmd_set_volume,
        prefix=("set volume", "set my volume"),
        category="meta")

    reg(name="change voice", handler=cmd_change_voice,
        prefix=("change voice", "change voice to", "set voice"),
        category="meta")

    reg(name="history", handler=cmd_history,
        aliases=("command history", "recent commands"),
        category="meta")

    reg(name="repeat", handler=cmd_repeat,
        aliases=("say that again", "repeat that"),
        category="meta")

    reg(name="save settings", handler=cmd_save_settings,
        aliases=("save config",),
        category="meta")

    reg(name="show settings", handler=cmd_show_settings,
        aliases=("settings", "configuration"),
        category="meta")

    reg(name="status", handler=cmd_status,
        aliases=("jarvis status", "system status"),
        category="meta")

    reg(name="version", handler=cmd_version,
        aliases=("about", "about jarvis"),
        category="meta")

    reg(name="ping", handler=cmd_ping,
        aliases=("are you there",),
        category="meta")

    reg(name="clear screen", handler=cmd_clear_screen,
        aliases=("cls", "clear"),
        category="meta")

    # ── AI ────────────────────────────────────────────────────────────────────
    reg(name="ask", handler=cmd_ask_ai,
        prefix=("ask", "ask ai", "ai"),
        category="ai",
        description="Ask the AI a question.")

    reg(name="enable ai", handler=cmd_enable_ai,
        aliases=("turn on ai",),
        category="ai")

    reg(name="disable ai", handler=cmd_disable_ai,
        aliases=("turn off ai",),
        category="ai")

    reg(name="ai model", handler=cmd_ai_model,
        prefix=("set ai model", "use model"),
        aliases=("ai model",),
        category="ai")

    reg(name="toggle ai", handler=cmd_toggle_ai,
        category="ai")

    # ── Fun ───────────────────────────────────────────────────────────────────
    reg(name="joke", handler=cmd_joke,
        aliases=("tell me a joke", "make me laugh"),
        category="fun")

    reg(name="flip coin", handler=cmd_flip_coin,
        aliases=("toss a coin", "heads or tails"),
        category="fun")

    reg(name="roll dice", handler=cmd_roll_dice,
        prefix=("roll", "roll a", "roll dice"),
        category="fun")

    reg(name="random number", handler=cmd_random_number,
        prefix=("random number", "give me a random number between"),
        aliases=("random",),
        category="fun")

    reg(name="word of the day", handler=cmd_word_of_the_day,
        category="fun")

    # ── System / OS-specific ─────────────────────────────────────────────────
    reg(name="settings", handler=cmd_open_settings,
        aliases=("open settings", "system settings", "windows settings",
                 "system preferences", "settings app"),
        category="system")

    reg(name="app store", handler=cmd_open_store,
        aliases=("microsoft store", "windows store", "software center"),
        category="system")

    reg(name="run command", handler=cmd_run_command,
        prefix=("run command", "execute", "shell"),
        category="system", dangerous=True,
        description="Run an arbitrary shell command. Requires confirmation.")

    reg(name="wifi status", handler=cmd_wifi_status,
        aliases=("wifi", "wireless status", "wifi info"),
        category="system")

    reg(name="bluetooth", handler=cmd_bluetooth_devices,
        aliases=("bluetooth devices", "paired devices"),
        category="system")

    reg(name="installed apps", handler=cmd_installed_apps,
        aliases=("installed programs", "list installed", "list packages"),
        category="system")

    reg(name="system update", handler=cmd_system_update,
        aliases=("check for updates", "windows update", "update system",
                 "software updates"),
        category="system")

    # ── Text tools ────────────────────────────────────────────────────────────
    reg(name="word count", handler=cmd_word_count,
        aliases=("count words",),
        category="text")

    reg(name="uppercase", handler=cmd_uppercase,
        prefix=("uppercase",),
        category="text")

    reg(name="lowercase", handler=cmd_lowercase,
        prefix=("lowercase",),
        category="text")

    # ── Reminders ─────────────────────────────────────────────────────────────
    reg(name="remind me", handler=cmd_reminder_set,
        prefix=("remind me", "set a reminder", "set reminder",
                "reminder for", "create reminder"),
        aliases=("reminder",),
        category="reminders",
        description="Set a reminder. Example: remind me to call John at 3pm")

    reg(name="my reminders", handler=cmd_reminder_list,
        aliases=("list reminders", "show reminders", "do i have reminders",
                 "what reminders", "check reminders"),
        category="reminders")

    reg(name="cancel reminder", handler=cmd_reminder_cancel,
        prefix=("cancel reminder", "delete reminder", "remove reminder"),
        aliases=("cancel all reminders",),
        category="reminders")

    # ── Weather ───────────────────────────────────────────────────────────────
    reg(name="weather", handler=cmd_weather_now,
        aliases=("current weather", "how is the weather", "what is the weather",
                 "how is it outside", "what is it like outside",
                 "what's the weather", "how's the weather"),
        prefix=("weather in", "weather for", "weather now in", "weather",
                "what's the weather in", "what is the weather in",
                "what's the weather like in", "how's the weather in"),
        category="weather")

    reg(name="forecast", handler=cmd_weather_forecast,
        aliases=("3 day forecast", "weather forecast", "this week weather"),
        prefix=("forecast for", "forecast in"),
        category="weather")

    # ── Lookups ───────────────────────────────────────────────────────────────
    reg(name="define", handler=cmd_define,
        prefix=("define", "definition of", "what does", "what is the meaning of"),
        category="lookup")

    reg(name="synonym", handler=cmd_synonym,
        prefix=("synonym", "synonyms for", "another word for", "similar word"),
        category="lookup")

    reg(name="stock price", handler=cmd_stock,
        prefix=("stock price", "stock", "share price"),
        aliases=("stocks",),
        category="lookup")

    reg(name="crypto price", handler=cmd_crypto,
        prefix=("crypto", "crypto price", "price of"),
        aliases=("bitcoin price", "ethereum price", "coin price"),
        category="lookup")

    reg(name="my ip", handler=cmd_ip_lookup,
        aliases=("what is my ip", "public ip", "my public ip"),
        category="lookup")

    reg(name="speed test", handler=cmd_speedtest,
        aliases=("test my speed", "internet speed", "check speed"),
        category="lookup")

    reg(name="qr code", handler=cmd_qr_code,
        prefix=("qr code", "qr code for", "generate qr", "make qr"),
        category="lookup")

    # ── Text tools ────────────────────────────────────────────────────────────
    reg(name="summarise", handler=cmd_summarise_clipboard,
        aliases=("summarize", "summarise clipboard", "summarize clipboard",
                 "summarize this", "tldr"),
        category="text")

    reg(name="generate password", handler=cmd_generate_password,
        aliases=("new password", "random password", "strong password"),
        prefix=("generate password",),
        category="text")

    reg(name="generate uuid", handler=cmd_uuid_generate,
        aliases=("uuid", "new uuid", "random uuid", "generate id"),
        category="text")

    reg(name="title case", handler=cmd_title_case,
        prefix=("title case",),
        aliases=("capitalise", "capitalize"),
        category="text")

    reg(name="encode url", handler=cmd_encode_url,
        aliases=("url encode",),
        category="text")

    reg(name="decode url", handler=cmd_decode_url,
        aliases=("url decode",),
        category="text")

    # ── Display ───────────────────────────────────────────────────────────────
    reg(name="brightness up", handler=cmd_brightness_up,
        aliases=("brighter", "increase brightness", "turn up brightness"),
        category="system")

    reg(name="brightness down", handler=cmd_brightness_down,
        aliases=("dimmer", "dim screen", "decrease brightness", "turn down brightness"),
        category="system")

    reg(name="screen off", handler=cmd_screen_off,
        aliases=("turn off screen", "turn off monitor", "sleep screen", "monitor off"),
        category="system")

    reg(name="do not disturb", handler=cmd_do_not_disturb,
        aliases=("focus mode", "silence notifications", "dnd", "focus assist"),
        category="system")

    # ── Window management ─────────────────────────────────────────────────────
    reg(name="snap left", handler=cmd_snap_left,
        aliases=("window left", "move left", "half screen left"),
        category="apps")

    reg(name="snap right", handler=cmd_snap_right,
        aliases=("window right", "move right", "half screen right"),
        category="apps")

    reg(name="new desktop", handler=cmd_new_virtual_desktop,
        aliases=("new virtual desktop", "add desktop", "create desktop"),
        category="apps")

    reg(name="next desktop", handler=cmd_next_desktop,
        aliases=("switch to next desktop", "desktop right"),
        category="apps")

    reg(name="previous desktop", handler=cmd_prev_desktop,
        aliases=("switch to previous desktop", "desktop left", "last desktop"),
        category="apps")

    reg(name="task view", handler=cmd_task_view,
        aliases=("show all windows", "window overview", "all windows"),
        category="apps")

    # ── File shortcuts ────────────────────────────────────────────────────────
    reg(name="open downloads", handler=cmd_open_downloads,
        aliases=("downloads folder", "go to downloads"),
        category="files")

    reg(name="open documents", handler=cmd_open_documents,
        aliases=("documents folder", "go to documents"),
        category="files")

    reg(name="open desktop folder", handler=cmd_open_desktop_folder,
        aliases=("desktop folder", "go to desktop"),
        category="files")

    reg(name="open pictures", handler=cmd_open_pictures,
        aliases=("pictures folder", "photos", "gallery"),
        category="files")

    reg(name="recent files", handler=cmd_recent_files,
        aliases=("recently modified", "latest files", "what did i work on"),
        category="files")

    reg(name="copy path", handler=cmd_copy_path,
        aliases=("copy current path", "copy directory path"),
        category="files")

    # ── Communication ─────────────────────────────────────────────────────────
    reg(name="compose email", handler=cmd_email_compose,
        aliases=("new email", "write email", "open mail"),
        prefix=("email about", "compose email"),
        category="communication")

    # ── Math extended ─────────────────────────────────────────────────────────
    reg(name="percentage", handler=cmd_percentage,
        prefix=("percentage", "what is", "how much is"),
        aliases=("percent of",),
        category="math")

    reg(name="is prime", handler=cmd_prime_check,
        prefix=("is it prime", "is prime", "prime check"),
        category="math")

    reg(name="factorial", handler=cmd_factorial,
        prefix=("factorial of", "factorial"),
        category="math")

    reg(name="square root", handler=cmd_square_root,
        prefix=("square root of", "square root", "sqrt of"),
        aliases=("root of",),
        category="math")

    reg(name="power of", handler=cmd_power,
        prefix=("power of", "to the power"),
        aliases=("squared", "cubed"),
        category="math")

    # ── Fun ───────────────────────────────────────────────────────────────────
    reg(name="quote", handler=cmd_quote,
        aliases=("inspirational quote", "give me a quote", "motivational quote",
                 "daily quote"),
        category="fun")

    reg(name="fun fact", handler=cmd_fun_fact,
        aliases=("random fact", "did you know", "interesting fact", "fact of the day"),
        category="fun")

    reg(name="magic 8 ball", handler=cmd_magic_8ball,
        aliases=("8 ball", "ask 8 ball", "shake the magic 8 ball"),
        prefix=("magic 8 ball",),
        category="fun")

    reg(name="rock paper scissors", handler=cmd_rock_paper_scissors,
        aliases=("rps",),
        prefix=("rock paper scissors",),
        category="fun")

    reg(name="countdown", handler=cmd_countdown,
        prefix=("countdown from", "count down from", "countdown"),
        category="fun")

    log.info("Registered %d commands.", len(state.commands))
