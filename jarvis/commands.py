"""All voice-command implementations.

Every handler has the signature ``(state: JarvisState, args: list[str])
-> str | None`` and is registered against one or more trigger phrases
in :mod:`jarvis.registry`. Handlers are grouped below under the same
section headings used by the original single-file script (time/date,
system info, application control, web search, and so on) so the
logical organisation is preserved even though the code now lives in a
package.
"""
from __future__ import annotations

from .deps import *  # noqa: F401,F403 -- see deps.py module docstring
from .models import Command, JarvisState, ClarificationNeeded
from .config import Settings
from .utils import *  # noqa: F401,F403 -- shared OS-action helpers
from .storage import data_file, load_json, save_json
from .when import parse_when


# ── §11.1  Time & Date ────────────────────────────────────────────────────────

def cmd_time(state: JarvisState, args: list[str]) -> str:
    return f"The time is {_now_str()}."


def cmd_date(state: JarvisState, args: list[str]) -> str:
    return f"Today is {_date_str()}."


def cmd_datetime(state: JarvisState, args: list[str]) -> str:
    return f"It is {_now_str()} on {_date_str()}."


# ── §11.2  Greetings & Identity ───────────────────────────────────────────────

def cmd_hello(state: JarvisState, args: list[str]) -> str:
    hour = datetime.datetime.now().hour
    if hour < 12:
        greeting = "Good morning"
    elif hour < 17:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"
    return f"{greeting}! I'm {state.settings.assistant_name}. How can I help you?"


def cmd_who_are_you(state: JarvisState, args: list[str]) -> str:
    return (
        f"I'm {state.settings.assistant_name}, your personal Windows voice assistant. "
        "I can control apps, search the web, manage files, and much more."
    )


def cmd_goodbye(state: JarvisState, args: list[str]) -> str:
    state.running = False
    return "Goodbye! Have a great day."


# ── §11.3  Help ───────────────────────────────────────────────────────────────

def cmd_help(state: JarvisState, args: list[str]) -> str:
    if args:
        target = " ".join(args).lower()
        for cmd in state.commands.values():
            if cmd.name == target or target in cmd.aliases:
                triggers = ", ".join(cmd.all_exact_triggers())
                pfx = ", ".join(f'"{p} …"' for p in cmd.all_prefix_triggers())
                lines = [
                    f"Command: {cmd.name}",
                    f"  Category : {cmd.category}",
                    f"  Triggers : {triggers}",
                ]
                if pfx:
                    lines.append(f"  Prefixes : {pfx}")
                if cmd.description:
                    lines.append(f"  Info     : {cmd.description}")
                return "\n".join(lines)
        return f'No command found matching "{target}".'

    by_cat: dict[str, list[str]] = {}
    for cmd in state.commands.values():
        by_cat.setdefault(cmd.category, []).append(cmd.name)

    lines = [f"=== {state.settings.assistant_name} — Available Commands ==="]
    for cat in sorted(by_cat):
        lines.append(f"\n[{cat.upper()}]")
        lines.append("  " + ", ".join(sorted(by_cat[cat])))
    lines.append('\nSay "help <command>" for details.')
    return "\n".join(lines)


# ── §11.4  System information ─────────────────────────────────────────────────

def cmd_sysinfo(state: JarvisState, args: list[str]) -> str:
    cpu = psutil.cpu_percent(interval=0.5)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    boot = datetime.datetime.fromtimestamp(psutil.boot_time())
    uptime = datetime.datetime.now() - boot
    hours, rem = divmod(int(uptime.total_seconds()), 3600)
    mins = rem // 60
    return (
        f"CPU: {cpu:.0f}%  |  "
        f"RAM: {mem.percent:.0f}% used ({_bytes_to_human(mem.used)} / {_bytes_to_human(mem.total)})  |  "
        f"Disk: {disk.percent:.0f}% used  |  "
        f"Uptime: {hours}h {mins}m"
    )


def cmd_cpu(state: JarvisState, args: list[str]) -> str:
    pct = psutil.cpu_percent(interval=0.5)
    cores = psutil.cpu_count(logical=False)
    threads = psutil.cpu_count(logical=True)
    freq = psutil.cpu_freq()
    freq_str = f" at {freq.current:.0f} MHz" if freq else ""
    return f"CPU usage is {pct:.0f}%{freq_str} ({cores} cores / {threads} threads)."


def cmd_memory(state: JarvisState, args: list[str]) -> str:
    m = psutil.virtual_memory()
    s = psutil.swap_memory()
    return (
        f"RAM: {_bytes_to_human(m.used)} used of {_bytes_to_human(m.total)} ({m.percent:.0f}%). "
        f"Swap: {_bytes_to_human(s.used)} used of {_bytes_to_human(s.total)}."
    )


def cmd_disk(state: JarvisState, args: list[str]) -> str:
    parts = psutil.disk_partitions()
    lines = []
    for p in parts:
        try:
            usage = psutil.disk_usage(p.mountpoint)
            lines.append(
                f"{p.device} ({p.mountpoint}): "
                f"{_bytes_to_human(usage.used)}/{_bytes_to_human(usage.total)} "
                f"({usage.percent:.0f}% used)"
            )
        except PermissionError:
            pass
    return "\n".join(lines) if lines else "Could not retrieve disk info."


def cmd_battery(state: JarvisState, args: list[str]) -> str:
    bat = psutil.sensors_battery()
    if bat is None:
        return "No battery detected (desktop system or driver unavailable)."
    status = "charging" if bat.power_plugged else "discharging"
    secs = bat.secsleft
    if secs == psutil.POWER_TIME_UNLIMITED:
        time_str = " (plugged in)"
    elif secs == psutil.POWER_TIME_UNKNOWN or secs < 0:
        time_str = ""
    else:
        h, m = divmod(secs // 60, 60)
        time_str = f", ~{h}h {m}m remaining"
    return f"Battery: {bat.percent:.0f}% — {status}{time_str}."


def cmd_network_info(state: JarvisState, args: list[str]) -> str:
    hostname = socket.gethostname()
    try:
        local_ip = socket.gethostbyname(hostname)
    except Exception:
        local_ip = "unknown"
    online = _internet_reachable()
    return (
        f"Hostname: {hostname}  |  Local IP: {local_ip}  |  "
        f"Internet: {'reachable' if online else 'unreachable'}."
    )


def cmd_processes(state: JarvisState, args: list[str]) -> str:
    procs = sorted(psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]),
                   key=lambda p: p.info.get("cpu_percent") or 0, reverse=True)[:10]
    lines = ["Top 10 processes by CPU:"]
    for p in procs:
        info = p.info
        lines.append(
            f"  {info['name']:<30} PID {info['pid']:<7} "
            f"CPU {(info['cpu_percent'] or 0):.1f}%  "
            f"MEM {(info['memory_percent'] or 0):.1f}%"
        )
    return "\n".join(lines)


def cmd_kill_process(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a process name. Example: kill process notepad"
    name = " ".join(args).lower()
    killed = []
    for p in psutil.process_iter(["pid", "name"]):
        if p.info["name"] and p.info["name"].lower().startswith(name):
            try:
                p.kill()
                killed.append(f"{p.info['name']} (PID {p.info['pid']})")
            except Exception as exc:
                log.warning("Could not kill %s: %s", p.info["name"], exc)
    if killed:
        return f"Killed: {', '.join(killed)}."
    return f'No process matching "{name}" found.'


# ── §11.5  Application control ────────────────────────────────────────────────

_APP_MAP: dict[str, dict[str, str]] = {
    # name : {"windows": exe, "linux": exe, "macos": app_name_or_bundle}
    "notepad":            {"windows": "notepad.exe",  "linux": "gedit",          "macos": "TextEdit"},
    "calculator":         {"windows": "calc.exe",      "linux": "gnome-calculator", "macos": "Calculator"},
    "paint":              {"windows": "mspaint.exe",   "linux": "gimp",           "macos": "Preview"},
    "wordpad":            {"windows": "wordpad.exe",   "linux": "libreoffice --writer", "macos": "TextEdit"},
    "task manager":       {"windows": "taskmgr.exe",   "linux": "gnome-system-monitor", "macos": "Activity Monitor"},
    "file explorer":      {"windows": "explorer.exe",  "linux": "nautilus",       "macos": "Finder"},
    "explorer":           {"windows": "explorer.exe",  "linux": "nautilus",       "macos": "Finder"},
    "files":              {"windows": "explorer.exe",  "linux": "nautilus",       "macos": "Finder"},
    "control panel":      {"windows": "control.exe",   "linux": "gnome-control-center", "macos": "System Preferences"},
    "command prompt":     {"windows": "cmd.exe",       "linux": "x-terminal-emulator", "macos": "Terminal"},
    "cmd":                {"windows": "cmd.exe",       "linux": "x-terminal-emulator", "macos": "Terminal"},
    "terminal":           {"windows": "wt.exe",        "linux": "x-terminal-emulator", "macos": "Terminal"},
    "windows terminal":   {"windows": "wt.exe",        "linux": "x-terminal-emulator", "macos": "Terminal"},
    "powershell":         {"windows": "powershell.exe", "linux": "pwsh",          "macos": "Terminal"},
    "registry editor":    {"windows": "regedit.exe",   "linux": "",               "macos": ""},
    "regedit":            {"windows": "regedit.exe",   "linux": "",               "macos": ""},
    "snipping tool":      {"windows": "snippingtool.exe", "linux": "gnome-screenshot", "macos": "Screenshot"},
    "magnifier":          {"windows": "magnify.exe",   "linux": "",               "macos": ""},
    "on screen keyboard":  {"windows": "osk.exe",      "linux": "onboard",        "macos": ""},
    "narrator":           {"windows": "narrator.exe",  "linux": "orca",           "macos": "VoiceOver"},
    "remote desktop":     {"windows": "mstsc.exe",     "linux": "remmina",        "macos": ""},
    "device manager":     {"windows": "devmgmt.msc",   "linux": "",               "macos": ""},
    "disk management":    {"windows": "diskmgmt.msc",  "linux": "gnome-disks",    "macos": "Disk Utility"},
    "services":           {"windows": "services.msc",  "linux": "",               "macos": ""},
    "event viewer":       {"windows": "eventvwr.msc",  "linux": "",               "macos": "Console"},
    "chrome":             {"windows": "chrome.exe",    "linux": "google-chrome",  "macos": "Google Chrome"},
    "firefox":            {"windows": "firefox.exe",   "linux": "firefox",        "macos": "Firefox"},
    "edge":               {"windows": "msedge.exe",    "linux": "microsoft-edge", "macos": "Microsoft Edge"},
    "vlc":                {"windows": "vlc.exe",       "linux": "vlc",            "macos": "VLC"},
    "spotify":            {"windows": "spotify.exe",   "linux": "spotify",        "macos": "Spotify"},
    "discord":            {"windows": "discord.exe",   "linux": "discord",        "macos": "Discord"},
    "slack":              {"windows": "slack.exe",     "linux": "slack",          "macos": "Slack"},
    "teams":              {"windows": "teams.exe",     "linux": "teams",          "macos": "Microsoft Teams"},
    "zoom":               {"windows": "zoom.exe",      "linux": "zoom",           "macos": "zoom.us"},
    "word":               {"windows": "winword.exe",   "linux": "libreoffice --writer", "macos": "Microsoft Word"},
    "excel":              {"windows": "excel.exe",     "linux": "libreoffice --calc",   "macos": "Microsoft Excel"},
    "powerpoint":         {"windows": "powerpnt.exe",  "linux": "libreoffice --impress", "macos": "Microsoft PowerPoint"},
    "outlook":            {"windows": "outlook.exe",   "linux": "thunderbird",    "macos": "Microsoft Outlook"},
    "vscode":             {"windows": "code.exe",      "linux": "code",           "macos": "Visual Studio Code"},
    "visual studio code": {"windows": "code.exe",      "linux": "code",           "macos": "Visual Studio Code"},
    "7zip":               {"windows": "7zfm.exe",      "linux": "file-roller",    "macos": "Archive Utility"},
}


def _resolve_app_target(app_name: str) -> str:
    """Return the OS-appropriate executable/app name for a logical app name."""
    entry = _APP_MAP[app_name]
    if IS_WINDOWS:
        return entry["windows"]
    if IS_LINUX:
        return entry["linux"]
    if IS_MACOS:
        return entry["macos"]
    return ""


def cmd_open_app(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What app would you like to open?"
    app_name = " ".join(args).lower().strip()

    # Exact map lookup
    target = None
    if app_name in _APP_MAP:
        target = _resolve_app_target(app_name)

    # Fuzzy map lookup
    if target is None:
        match = rfuzz_process.extractOne(
            app_name, list(_APP_MAP.keys()), scorer=fuzz.WRatio
        )
        if match and match[1] >= 70:
            app_name = match[0]
            target = _resolve_app_target(app_name)

    if target:
        ok, detail = _open_application(target)
        if ok:
            return f"Opening {app_name}."
        return f'Could not open {app_name} (tried "{detail}"). Is it installed?'

    if app_name in _APP_MAP:
        return f'"{app_name}" has no known equivalent on {OS_NAME}.'

    # Fall back: try to run as-is (covers arbitrary executables/commands)
    ok, detail = _open_application(app_name)
    if ok:
        return f'Attempting to open "{app_name}".'
    return f'Could not find or open "{app_name}".'


def cmd_close_window(state: JarvisState, args: list[str]) -> str:
    title = _get_active_window_title()
    if _close_active_window():
        return f"Closed window: {title}" if title else "Closed active window."
    return "Could not close the active window on this platform."


def cmd_minimize_window(state: JarvisState, args: list[str]) -> str:
    if _minimize_active_window():
        return "Window minimised."
    return "Could not minimise the active window on this platform."


def cmd_maximize_window(state: JarvisState, args: list[str]) -> str:
    if _maximize_active_window():
        return "Window maximised."
    return "Could not maximise the active window on this platform."


def cmd_switch_window(state: JarvisState, args: list[str]) -> str:
    if _switch_window():
        return "Switched to the next window."
    return "Could not switch windows on this platform."


def cmd_show_desktop(state: JarvisState, args: list[str]) -> str:
    if _show_desktop():
        return "Showing desktop."
    return "Could not show desktop on this platform."


def cmd_lock(state: JarvisState, args: list[str]) -> str:
    if _lock_screen():
        return "Workstation locked."
    return f"Lock is not available on this {OS_NAME} configuration."


def cmd_sleep(state: JarvisState, args: list[str]) -> str:
    if _system_sleep():
        return "Putting system to sleep."
    return f"Sleep is not available on this {OS_NAME} configuration."


def cmd_restart(state: JarvisState, args: list[str]) -> str:
    if _system_restart(30):
        return 'System will restart in 30 seconds. Say "cancel restart" to abort.'
    return f"Restart is not available on this {OS_NAME} configuration."


def cmd_cancel_restart(state: JarvisState, args: list[str]) -> str:
    if _system_cancel_shutdown():
        return "Restart cancelled."
    return "Could not cancel restart (or it already started) on this platform."


def cmd_shutdown(state: JarvisState, args: list[str]) -> str:
    if _system_shutdown(60):
        return 'System will shut down in 60 seconds. Say "cancel shutdown" to abort.'
    return f"Shutdown is not available on this {OS_NAME} configuration."


def cmd_cancel_shutdown(state: JarvisState, args: list[str]) -> str:
    if _system_cancel_shutdown():
        return "Shutdown cancelled."
    return "Could not cancel shutdown (or it already started) on this platform."


# ── §11.6  Web & Search ───────────────────────────────────────────────────────

def _url_query(text: str) -> str:
    """
    Percent-encode text for use as a URL query-string value (spaces become
    '+'; characters with special meaning in a URL — '&', '#', '%', '?',
    etc. — are escaped). Building query strings with plain "+".join(args)
    let a query containing one of those characters produce a malformed
    URL, or inject an unintended extra query parameter.
    """
    import urllib.parse
    return urllib.parse.quote_plus(text)


def cmd_search_web(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What would you like to search for?"
    query = _url_query(" ".join(args))
    _open_url(f"https://www.google.com/search?q={query}")
    return f'Searching Google for "{" ".join(args)}".'


def cmd_youtube(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I search on YouTube?"
    query = _url_query(" ".join(args))
    _open_url(f"https://www.youtube.com/results?search_query={query}")
    return f'Searching YouTube for "{" ".join(args)}".'


def cmd_open_url(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide a URL."
    url = args[0]
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    _open_url(url)
    return f"Opening {url}."


def cmd_wikipedia(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What topic should I look up on Wikipedia?"
    import urllib.parse
    title = "_".join(args)
    # Wikipedia titles use '_' for spaces in the URL path; keep that
    # literal but percent-encode anything else that could break the URL
    # (&, #, %, non-ASCII characters, etc.).
    encoded = urllib.parse.quote(title, safe="_")
    _open_url(f"https://en.wikipedia.org/wiki/{encoded}")
    return f'Opening Wikipedia for "{" ".join(args)}".'


def cmd_weather(state: JarvisState, args: list[str]) -> str:
    location = " ".join(args) if args else "my location"
    query = _url_query(f"weather {location}")
    _open_url(f"https://www.google.com/search?q={query}")
    return f"Opening weather for {location}."


def cmd_maps(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Where would you like to navigate?"
    query = _url_query(" ".join(args))
    _open_url(f"https://www.google.com/maps/search/{query}")
    return f'Opening Google Maps for "{" ".join(args)}".'


def cmd_translate(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide text to translate."
    query = _url_query(" ".join(args))
    _open_url(f"https://translate.google.com/?q={query}")
    return f'Opening Google Translate for "{" ".join(args)}".'


def cmd_news(state: JarvisState, args: list[str]) -> str:
    if args:
        query = _url_query(" ".join(args))
        _open_url(f"https://news.google.com/search?q={query}")
        return f'Opening news for "{" ".join(args)}".'
    _open_url("https://news.google.com")
    return "Opening Google News."


# ── §11.7  Clipboard ──────────────────────────────────────────────────────────

def cmd_clipboard_read(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste()
        if not text:
            return "The clipboard is empty."
        preview = text[:200] + ("…" if len(text) > 200 else "")
        state.clipboard_history.append(text)
        return f"Clipboard contains: {preview}"
    except Exception as exc:
        return f"Could not read clipboard: {friendly_error(exc)}."


def cmd_clipboard_copy(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide text to copy."
    text = " ".join(args)
    try:
        pyperclip.copy(text)
        state.clipboard_history.append(text)
        return f"Copied to clipboard: {text[:80]}"
    except Exception as exc:
        return f"Could not copy: {friendly_error(exc)}."


def cmd_clipboard_clear(state: JarvisState, args: list[str]) -> str:
    try:
        pyperclip.copy("")
        return "Clipboard cleared."
    except Exception as exc:
        return f"Could not clear clipboard: {friendly_error(exc)}."


def cmd_clipboard_history(state: JarvisState, args: list[str]) -> str:
    if not state.clipboard_history:
        return "No clipboard history this session."
    lines = ["Clipboard history (this session):"]
    for i, entry in enumerate(reversed(state.clipboard_history[-10:]), 1):
        preview = entry[:80].replace("\n", "↵")
        lines.append(f"  {i}. {preview}")
    return "\n".join(lines)


def cmd_paste(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    if _hotkey(mod, "v"):
        return "Pasted from clipboard."
    return "Paste unavailable — no display server detected."


# ── §11.8  Keyboard / Mouse automation ───────────────────────────────────────

def cmd_type_text(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I type?"
    if not _pyautogui_available():
        return "Keyboard automation unavailable — no display server detected."
    text = " ".join(args)
    try:
        pyautogui.typewrite(text, interval=0.03)
        return f"Typed: {text[:80]}"
    except Exception as exc:
        return f"Could not type text: {friendly_error(exc)}."


def cmd_press_key(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Which key should I press?"
    if not _pyautogui_available():
        return "Key press unavailable — no display server detected."
    key = "+".join(args)
    try:
        keys = [k.strip() for k in key.split("+")]
        ok = _hotkey(*keys) if len(keys) > 1 else _press(keys[0])
        return f"Pressed: {key}" if ok else f'Could not press key "{key}".'
    except Exception as exc:
        return f'Could not press key "{key}": {friendly_error(exc)}.'


def cmd_screenshot(state: JarvisState, args: list[str]) -> str:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    desktop = pathlib.Path.home() / "Desktop"
    if not desktop.exists():
        desktop = pathlib.Path.home()
    path = desktop / f"screenshot_{ts}.png"
    if _take_screenshot(path):
        return f"Screenshot saved to {path}"
    return (
        "Screenshot failed. On Linux, install gnome-screenshot or scrot: "
        "sudo apt install gnome-screenshot"
    )


def cmd_scroll(state: JarvisState, args: list[str]) -> str:
    if not _pyautogui_available():
        return "Scroll unavailable — no display server detected."
    direction = args[0].lower() if args else "down"
    amount = int(args[1]) if len(args) > 1 and args[1].isdigit() else 5
    clicks = amount if direction == "up" else -amount
    try:
        pyautogui.scroll(clicks)
        return f"Scrolled {direction} by {amount}."
    except Exception as exc:
        return f"Scroll failed: {friendly_error(exc)}."


def cmd_click(state: JarvisState, args: list[str]) -> str:
    if not _pyautogui_available():
        return "Mouse click unavailable — no display server detected."
    button = args[0].lower() if args else "left"
    try:
        if button in ("left", "right", "middle"):
            pyautogui.click(button=button)
            return f"{button.capitalize()} click."
        pyautogui.click()
        return "Clicked."
    except Exception as exc:
        return f"Click failed: {friendly_error(exc)}."


def cmd_double_click(state: JarvisState, args: list[str]) -> str:
    if not _pyautogui_available():
        return "Double-click unavailable — no display server detected."
    try:
        pyautogui.doubleClick()
        return "Double-clicked."
    except Exception as exc:
        return f"Double-click failed: {friendly_error(exc)}."


def cmd_undo(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Undo." if _hotkey(mod, "z") else "Undo unavailable."


def cmd_redo(state: JarvisState, args: list[str]) -> str:
    # macOS: Cmd+Shift+Z; Windows/Linux: Ctrl+Y
    ok = _hotkey("command", "shift", "z") if IS_MACOS else _hotkey("ctrl", "y")
    return "Redo." if ok else "Redo unavailable."


def cmd_select_all(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Selected all." if _hotkey(mod, "a") else "Select all unavailable."


def cmd_copy(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Copied." if _hotkey(mod, "c") else "Copy unavailable."


def cmd_cut(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Cut." if _hotkey(mod, "x") else "Cut unavailable."


def cmd_save(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Saved." if _hotkey(mod, "s") else "Save shortcut unavailable."


def cmd_find(state: JarvisState, args: list[str]) -> str:
    mod = "command" if IS_MACOS else "ctrl"
    return "Opened Find." if _hotkey(mod, "f") else "Find shortcut unavailable."


# ── §11.9  Volume & Media ─────────────────────────────────────────────────────

def cmd_volume_up(state: JarvisState, args: list[str]) -> str:
    steps = int(args[0]) if args and args[0].isdigit() else 5
    if _system_volume_step("up", steps):
        return f"Volume up by {steps}."
    return f"Could not adjust volume on {OS_NAME}."


def cmd_volume_down(state: JarvisState, args: list[str]) -> str:
    steps = int(args[0]) if args and args[0].isdigit() else 5
    if _system_volume_step("down", steps):
        return f"Volume down by {steps}."
    return f"Could not adjust volume on {OS_NAME}."


def cmd_mute(state: JarvisState, args: list[str]) -> str:
    if _system_mute_toggle():
        return "Toggled mute."
    return f"Could not toggle mute on {OS_NAME}."


def cmd_mute_jarvis(state: JarvisState, args: list[str]) -> str:
    state.muted = True
    return ""  # Can't speak if muted!


def cmd_unmute_jarvis(state: JarvisState, args: list[str]) -> str:
    state.muted = False
    return f"I'm back! Volume: {state.volume * 100:.0f}%."


def cmd_play_pause(state: JarvisState, args: list[str]) -> str:
    if _media_key("play"):
        return "Play/Pause toggled."
    return f"Media key unavailable on {OS_NAME}."


def cmd_next_track(state: JarvisState, args: list[str]) -> str:
    if _media_key("next"):
        return "Next track."
    return f"Media key unavailable on {OS_NAME}."


def cmd_prev_track(state: JarvisState, args: list[str]) -> str:
    if _media_key("prev"):
        return "Previous track."
    return f"Media key unavailable on {OS_NAME}."


def cmd_stop_media(state: JarvisState, args: list[str]) -> str:
    if _media_key("stop"):
        return "Media stopped."
    return f"Media key unavailable on {OS_NAME}."


# ── §11.10  File & Folder ─────────────────────────────────────────────────────

def cmd_open_folder(state: JarvisState, args: list[str]) -> str:
    if not args:
        path = pathlib.Path.home()
    else:
        raw = " ".join(args)
        aliases = {
            "desktop": pathlib.Path.home() / "Desktop",
            "documents": pathlib.Path.home() / "Documents",
            "downloads": pathlib.Path.home() / "Downloads",
            "pictures": pathlib.Path.home() / "Pictures",
            "music": pathlib.Path.home() / "Music",
            "videos": pathlib.Path.home() / "Videos",
            "home": pathlib.Path.home(),
            "temp": pathlib.Path(tempfile.gettempdir()),
        }
        path = aliases.get(raw.lower(), pathlib.Path(raw))

    if path.exists():
        if _open_path(path):
            return f"Opened {path}."
        return f"Could not open {path} — no file manager available on {OS_NAME}."
    return f"Folder not found: {path}"


def cmd_create_folder(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a folder name or path."
    path = pathlib.Path(" ".join(args)).expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True)
        return f"Created folder: {path}"
    except Exception as exc:
        return f"Could not create folder: {friendly_error(exc)}."


def cmd_delete_file(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please specify a file path to delete."
    path = pathlib.Path(" ".join(args)).expanduser()
    if not path.exists():
        return f"File not found: {path}"
    try:
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return f"Deleted: {path}"
    except Exception as exc:
        return f"Could not delete: {friendly_error(exc)}."


def cmd_list_files(state: JarvisState, args: list[str]) -> str:
    if args:
        path = pathlib.Path(" ".join(args)).expanduser()
    else:
        path = pathlib.Path.cwd()
    if not path.exists():
        return f"Path not found: {path}"
    items = sorted(path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = [f"Contents of {path}:"]
    for item in items[:30]:
        prefix = "[DIR] " if item.is_dir() else "      "
        lines.append(f"  {prefix}{item.name}")
    if len(items) > 30:
        lines.append(f"  … and {len(items) - 30} more items.")
    return "\n".join(lines)


_FIND_SECONDS = 6.0
_FIND_SKIP = {"node_modules", "__pycache__", "venv", "site-packages", "AppData", "Library"}


def cmd_find_file(state: JarvisState, args: list[str]) -> str:
    """Newest matches first, so "the pdf I downloaded yesterday" is near the top."""
    if not args:
        return "Please specify a filename to search for."
    wanted = [w for w in " ".join(args).lower().replace("*", " ").split() if w]
    if not wanted:
        return "Please specify part of the file's name."
    home = pathlib.Path.home()
    found: list[tuple[float, str]] = []
    stop_at = time.monotonic() + _FIND_SECONDS
    # The usual places first, in case time runs out
    roots = [home / d for d in ("Desktop", "Downloads", "Documents")] + [home]
    seen: set[str] = set()
    for root in roots:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in _FIND_SKIP
                       and os.path.join(folder, d) not in seen]
            seen.add(folder)
            for name in files + dirs:
                if all(w in name.lower() for w in wanted):
                    path = os.path.join(folder, name)
                    try:
                        found.append((os.path.getmtime(path), path))
                    except OSError:
                        continue
            if time.monotonic() > stop_at:
                break
    ran_out = time.monotonic() > stop_at
    note = " I ran out of time, so there may be more." if ran_out else ""
    if not found:
        return f'No files found matching "{" ".join(args)}".{note}'
    lines = [f"Found {len(found)} file{'s' if len(found) != 1 else ''}, newest first:{note}"]
    for mtime, path in sorted(found, reverse=True)[:10]:
        lines.append(f"  {path} (changed {datetime.datetime.fromtimestamp(mtime):%A %d %B %Y})")
    return "\n".join(lines)


def cmd_disk_space(state: JarvisState, args: list[str]) -> str:
    return cmd_disk(state, args)


def cmd_empty_trash(state: JarvisState, args: list[str]) -> str:
    if _empty_trash():
        label = "Recycle Bin" if IS_WINDOWS else "Trash"
        return f"{label} emptied."
    return f"Could not empty trash on this {OS_NAME} configuration."


# ── §11.11  Timers & Stopwatch ────────────────────────────────────────────────

_TIMERS_FILE = data_file("timers.json")
_MAX_TIMER = 7 * 24 * 3600


def _save_timers(state: JarvisState) -> None:
    """Caller holds timers_lock. A timer still runs if this fails."""
    try:
        save_json(_TIMERS_FILE, [t for t in state.timers if not t["fired"]])
    except OSError as exc:
        log.error("Could not save timers: %s", exc)


def restore_timers(state: JarvisState) -> None:
    """Pick up timers that were running when Jarvis was last closed."""
    saved = load_json(_TIMERS_FILE, [], "timers")
    with state.timers_lock:
        for t in saved:
            if (isinstance(t, dict) and isinstance(t.get("id"), int)
                    and isinstance(t.get("end"), (int, float))
                    and isinstance(t.get("duration"), (int, float))):
                state.timers.append({"name": "", **t, "fired": False})


def timer_name(timer: dict) -> str:
    """"pasta timer", or "10 minute timer" if it has no name."""
    if timer.get("name"):
        return f"{timer['name']} timer"
    # "1 hour and 30 minutes" -> "1 hour and 30 minute timer"
    return re.sub(r"s$", "", spoken_duration(timer["duration"])) + " timer"


def cmd_timer_set(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    secs = _duration_to_seconds(text)
    if secs is None or secs <= 0:
        return "I couldn't tell how long. Try: set a timer for 5 minutes."
    if secs > _MAX_TIMER:
        return "That's too long for a timer. Ask me for a reminder instead."
    name = re.sub(r"^(?:(?:for|to|called|named|the|my|a|an) )+", "", strip_duration(text) + " ")
    name = re.sub(r"\b(?:timer|for|please)\b", "", name).strip(" ,.")[:60]

    with state.timers_lock:
        timer_id = max((t["id"] for t in state.timers if not t["fired"]), default=0) + 1
        state.timers = [t for t in state.timers if not t["fired"]]
        state.timers.append({"id": timer_id, "end": time.time() + secs,
                             "duration": secs, "name": name, "fired": False})
        _save_timers(state)
    called = f" for {name}" if name else ""
    return f"Timer #{timer_id}{called} set for {spoken_duration(secs)}."


def cmd_timer_list(state: JarvisState, args: list[str]) -> str:
    with state.timers_lock:
        active = sorted((t for t in state.timers if not t["fired"]), key=lambda t: t["end"])
    if not active:
        return "No active timers."
    now = time.time()
    return "\n".join(f"Timer #{t['id']}, {timer_name(t)}: {spoken_duration(t['end'] - now)} left."
                     for t in active)


def cmd_timer_cancel(state: JarvisState, args: list[str]) -> str:
    which = re.sub(r"\b(?:the|my|timer|for|number)\b|#", " ", " ".join(args).lower())
    which = " ".join(which.split())
    with state.timers_lock:
        active = [t for t in state.timers if not t["fired"]]
        if which in ("", "all", "s"):
            chosen = active
        elif which.isdigit():
            chosen = [t for t in active if t["id"] == int(which)]
        else:
            chosen = [t for t in active if which in timer_name(t)]
        if which not in ("", "all", "s") and not chosen:
            return f"There's no timer {which}."
        for t in chosen:
            t["fired"] = True
        _save_timers(state)
    if not chosen:
        return "No active timers."
    if len(chosen) == 1:
        return f"Cancelled the {timer_name(chosen[0])}."
    return f"Cancelled {len(chosen)} timers."


def cmd_stopwatch_start(state: JarvisState, args: list[str]) -> str:
    state.stopwatch_start = time.time()
    return "Stopwatch started."


def cmd_stopwatch_stop(state: JarvisState, args: list[str]) -> str:
    if state.stopwatch_start is None:
        return 'No stopwatch running. Say "start stopwatch" first.'
    elapsed = time.time() - state.stopwatch_start
    state.stopwatch_start = None
    h, rem = divmod(int(elapsed), 3600)
    m, s = divmod(rem, 60)
    ms = int((elapsed % 1) * 1000)
    return f"Stopwatch stopped: {h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def cmd_stopwatch_read(state: JarvisState, args: list[str]) -> str:
    if state.stopwatch_start is None:
        return "Stopwatch is not running."
    elapsed = time.time() - state.stopwatch_start
    h, rem = divmod(int(elapsed), 3600)
    m, s = divmod(rem, 60)
    return f"Elapsed: {h:02d}:{m:02d}:{s:02d}"


# ── §11.12  Math & Conversions ────────────────────────────────────────────────

def _bounded_power(a: float, b: float) -> float:
    """a ** b, refusing results so large that working them out would freeze Jarvis."""
    if abs(a) > 1 and b * math.log2(abs(a)) > 1000:
        raise OverflowError("result too large")
    result = a ** b
    if isinstance(result, complex):
        raise ValueError("no real answer")
    return result


_SAFE_CALC_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: _bounded_power(a, b),
}
_SAFE_CALC_UNARYOPS = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
}
_SAFE_CALC_FUNCS = {
    "sqrt": math.sqrt,
}


def _safe_calc_eval(node: ast.AST):
    """Recursively evaluate one node of a parsed arithmetic expression."""
    if isinstance(node, ast.Expression):
        return _safe_calc_eval(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        raise ValueError("only numeric constants are allowed")
    if isinstance(node, ast.BinOp):
        op = _SAFE_CALC_BINOPS.get(type(node.op))
        if op is None:
            raise ValueError(f"operator {type(node.op).__name__} is not allowed")
        return op(_safe_calc_eval(node.left), _safe_calc_eval(node.right))
    if isinstance(node, ast.UnaryOp):
        op = _SAFE_CALC_UNARYOPS.get(type(node.op))
        if op is None:
            raise ValueError(f"unary operator {type(node.op).__name__} is not allowed")
        return op(_safe_calc_eval(node.operand))
    if isinstance(node, ast.Call):
        if (not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_CALC_FUNCS
                or node.keywords or len(node.args) != 1):
            raise ValueError("only sqrt(x) is allowed as a function call")
        return _SAFE_CALC_FUNCS[node.func.id](_safe_calc_eval(node.args[0]))
    raise ValueError(f"unsupported expression: {type(node).__name__}")


def _safe_calc(expr: str):
    """
    Evaluate a simple arithmetic expression WITHOUT eval()/exec(). Only
    numeric literals, + - * / // % **, unary +/-, parentheses, and a
    single-argument sqrt(...) call are permitted — parsing the text into an
    AST first and walking it by hand (rather than eval() with a restricted
    __builtins__) means there is no code-execution surface to escape from
    in the first place, regardless of how the input string is constructed.
    """
    tree = ast.parse(expr, mode="eval")
    return _safe_calc_eval(tree)


def cmd_calculate(state: JarvisState, args: list[str]) -> str:
    original = " ".join(args)
    expr = original

    # Turn "square root of X" / "sqrt of X" into sqrt(X) *before* the other
    # substitutions, capturing the operand into real parentheses. (The
    # previous version replaced the phrase with the bare text "math.sqrt"
    # with no parens or argument, so "square root of 16" became the
    # invalid expression "math.sqrt 16" and always failed to evaluate.)
    expr = re.sub(r"\bsquare root of\s+([\d.]+)", r"sqrt(\1)", expr, flags=re.I)
    expr = re.sub(r"\bsqrt of\s+([\d.]+)", r"sqrt(\1)", expr, flags=re.I)

    # Remaining natural-language operators
    expr = re.sub(r"\bplus\b", "+", expr, flags=re.I)
    expr = re.sub(r"\bminus\b", "-", expr, flags=re.I)
    expr = re.sub(r"\btimes\b|\bmultiplied by\b", "*", expr, flags=re.I)
    expr = re.sub(r"\bdivided by\b", "/", expr, flags=re.I)
    expr = re.sub(r"\bto the power of\b|\bpow\b|\^", "**", expr, flags=re.I)
    expr = re.sub(r"\bpercent\b", "/100", expr, flags=re.I)

    # Allowlist: only digits/operators/parens/whitespace and the literal
    # word "sqrt" (the one function name _safe_calc understands).
    if re.search(r"[a-zA-Z]", expr.replace("sqrt", "")):
        return f'I can only evaluate numeric expressions. I got: "{original}"'

    try:
        result = _safe_calc(expr)
        float(result)       # too big to work with is too big to say
    except ZeroDivisionError:
        return f'Cannot divide by zero: "{original}"'
    except OverflowError:
        return "That number is too big for me."
    except Exception:
        return f'Could not evaluate: "{original}"'

    if isinstance(result, float):
        result_str = str(int(result)) if result.is_integer() else f"{result:.6g}"
    else:
        result_str = str(result)
    if len(result_str) > 16:
        result_str = f"about {float(result):.4g}"
    return f"{original} = {result_str}"


def cmd_convert(state: JarvisState, args: list[str]) -> str:
    """
    Handle unit conversions: "convert 100 fahrenheit to celsius", etc.
    """
    text = " ".join(args).lower()

    conversions: dict[str, Callable[[float], tuple[float, str]]] = {
        # Temperature
        "fahrenheit to celsius": lambda v: ((v - 32) * 5 / 9, "°C"),
        "celsius to fahrenheit": lambda v: (v * 9 / 5 + 32, "°F"),
        "kelvin to celsius":     lambda v: (v - 273.15, "°C"),
        "celsius to kelvin":     lambda v: (v + 273.15, "K"),
        # Length
        "miles to kilometers":   lambda v: (v * 1.60934, "km"),
        "kilometers to miles":   lambda v: (v / 1.60934, "mi"),
        "feet to meters":        lambda v: (v * 0.3048, "m"),
        "meters to feet":        lambda v: (v / 0.3048, "ft"),
        "inches to centimeters": lambda v: (v * 2.54, "cm"),
        "centimeters to inches": lambda v: (v / 2.54, "in"),
        # Weight
        "pounds to kilograms":   lambda v: (v * 0.453592, "kg"),
        "kilograms to pounds":   lambda v: (v / 0.453592, "lb"),
        "ounces to grams":       lambda v: (v * 28.3495, "g"),
        "grams to ounces":       lambda v: (v / 28.3495, "oz"),
    }

    m = re.search(r"([\d.]+)", text)
    if not m:
        return "Please provide a value to convert. Example: convert 100 celsius to fahrenheit"

    value = float(m.group(1))
    for key, fn in conversions.items():
        if key in text:
            result, unit = fn(value)
            return f"{value} → {result:.4g} {unit}"

    return (
        "I can convert: temperature (Fahrenheit/Celsius/Kelvin), "
        "length (miles/km, feet/meters, inches/cm), "
        "weight (pounds/kg, ounces/grams)."
    )


# ── §11.13  Notes & Reminders ────────────────────────────────────────────────

_NOTES_FILE = data_file("notes.json")


def _load_notes() -> list[dict]:
    notes = load_json(_NOTES_FILE, [], "notes")
    return [n for n in notes if isinstance(n, dict) and "id" in n and "text" in n]


def _save_notes(notes: list[dict]) -> None:
    save_json(_NOTES_FILE, notes)


def cmd_take_note(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What should I note down?"
    text = " ".join(args)
    notes = _load_notes()
    entry = {
        "id": max((n["id"] for n in notes), default=0) + 1,
        "text": text,
        "ts": datetime.datetime.now().isoformat(timespec="seconds"),
    }
    notes.append(entry)
    _save_notes(notes)
    return f"Note #{entry['id']} saved: {text[:60]}"


def cmd_read_notes(state: JarvisState, args: list[str]) -> str:
    notes = _load_notes()
    if not notes:
        return "You have no saved notes."
    lines = [f"You have {len(notes)} note(s):"]
    for n in notes[-10:]:
        lines.append(f"  #{n['id']} [{n.get('ts', '')[:10]}]: {n['text'][:200]}")
    return "\n".join(lines)


def describe_delete_note(state: JarvisState, args: list[str]) -> str:
    text = next((n["text"] for n in _load_notes() if args[:1] == [str(n["id"])]), "")
    return f"delete note {' '.join(args)}" + (f": {text[:80]}" if text else "")


def cmd_delete_note(state: JarvisState, args: list[str]) -> str:
    if not args or not args[0].isdigit():
        return "Please specify a note number to delete. Example: delete note 3"
    nid = int(args[0])
    notes = _load_notes()
    before = len(notes)
    notes = [n for n in notes if n["id"] != nid]
    if len(notes) == before:
        return f"Note #{nid} not found."
    _save_notes(notes)
    return f"Note #{nid} deleted."


def cmd_clear_notes(state: JarvisState, args: list[str]) -> str:
    _save_notes([])
    return "All notes cleared."


# ── §11.14  Jarvis configuration & meta ──────────────────────────────────────

def cmd_set_volume(state: JarvisState, args: list[str]) -> str:
    if not args:
        return f"Current Jarvis volume: {state.volume * 100:.0f}%"
    m = re.search(r"(\d+)", " ".join(args))
    if not m:
        return "Please provide a percentage. Example: set volume 75"
    pct = max(0, min(100, int(m.group(1))))
    state.volume = pct / 100
    return f"Jarvis volume set to {pct}%."


def cmd_change_voice(state: JarvisState, args: list[str]) -> str:
    voices = {
        "aria": "en-US-AriaNeural",
        "jenny": "en-US-JennyNeural",
        "guy": "en-US-GuyNeural",
        "ryan": "en-GB-RyanNeural",
        "sonia": "en-GB-SoniaNeural",
        "natasha": "en-AU-NatashaNeural",
        "william": "en-AU-WilliamNeural",
    }
    if not args:
        available = ", ".join(voices.keys())
        return f"Available voices: {available}. Example: change voice to jenny"
    name = " ".join(args).lower()
    for key, voice_id in voices.items():
        if key in name:
            state.settings.tts_voice = voice_id
            return f"Voice changed to {key.capitalize()} ({voice_id})."
    return f'Voice "{name}" not recognised. Try: {", ".join(voices.keys())}.'


def cmd_history(state: JarvisState, args: list[str]) -> str:
    if not state.history:
        return "No command history yet."
    n = int(args[0]) if args and args[0].isdigit() else 10
    recent = state.history[-n:]
    lines = [f"Last {len(recent)} command(s):"]
    for h in reversed(recent):
        lines.append(f"  [{h['ts']}] {h['query']}")
    return "\n".join(lines)


def cmd_repeat(state: JarvisState, args: list[str]) -> str:
    if not state.last_response:
        return "Nothing to repeat."
    return state.last_response


def cmd_save_settings(state: JarvisState, args: list[str]) -> str:
    state.settings.save()
    return "Settings saved."


def cmd_show_settings(state: JarvisState, args: list[str]) -> str:
    lines = ["Current settings:"]
    for k, v in state.settings.__dict__.items():
        if not k.startswith("_"):
            lines.append(f"  {k}: {v}")
    return "\n".join(lines)


def active_ai(settings: Settings, claude_available: bool) -> str | None:
    """Which AI answers right now: "claude", "local" or None."""
    provider = settings.ai_provider
    if provider in ("auto", "claude") and claude_available:
        return "claude"
    if provider == "local" or (provider == "auto" and settings.ai_enabled):
        return "local"
    return None


def cmd_toggle_ai(state: JarvisState, args: list[str]) -> str:
    if state.settings.ai_provider == "off":
        return cmd_enable_ai(state, args)
    return cmd_disable_ai(state, args)


# ── §11.15  AI integration (Ollama / OpenAI-compatible) ──────────────────────

def cmd_ask_ai(state: JarvisState, args: list[str]) -> str:
    if state.settings.ai_provider != "local" and not state.settings.ai_enabled:
        return (
            'AI is disabled. Say "enable AI" to turn it on. You need to be '
            "signed in to Claude, or to have a local AI server running."
        )
    if not args:
        return "What would you like to ask the AI?"
    prompt = " ".join(args)

    # Build full conversation history for context (last 5 turns)
    messages = [{"role": "system", "content": state.settings.ai_system_prompt}]
    for h in state.history[-5:]:
        messages.append({"role": "user", "content": h["query"]})
        if h["response"]:
            messages.append({"role": "assistant", "content": h["response"]})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": state.settings.ai_model,
        "messages": messages,
        "stream": False,
    }

    try:
        resp = requests.post(
            state.settings.ai_base_url.replace("/api/generate", "/api/chat"),
            json=payload,
            timeout=state.settings.http_timeout,
        )
        resp.raise_for_status()
        data = resp.json()
    except requests.exceptions.ConnectionError:
        return "Could not reach the AI endpoint. Is it running?"
    except Exception as exc:
        return f"AI request failed: {friendly_error(exc)}."

    return _extract_ai_reply(data)


def _extract_ai_reply(data: dict) -> str:
    """
    Pull the reply text out of either shape of chat response, since
    ai_base_url may point at Ollama's native API or at any other
    OpenAI-compatible server (LM Studio, vLLM, llama.cpp server, the real
    OpenAI API, etc.):

      Ollama  /api/chat:          {"message": {"content": "..."}}
      OpenAI-compatible /chat/completions:
                                   {"choices": [{"message": {"content": "..."}}]}
                                   (or, for older completion-style APIs,
                                   {"choices": [{"text": "..."}]})
    """
    message = data.get("message")
    if isinstance(message, dict) and message.get("content"):
        return message["content"].strip()

    choices = data.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0]
        if isinstance(first, dict):
            msg = first.get("message")
            content = (msg.get("content") if isinstance(msg, dict) else None) or first.get("text")
            if content:
                return content.strip()

    return "No response from AI."


def cmd_enable_ai(state: JarvisState, args: list[str]) -> str:
    state.settings.ai_enabled = True
    if state.settings.ai_provider == "off":
        state.settings.ai_provider = "auto"
    return "AI enabled."


def cmd_disable_ai(state: JarvisState, args: list[str]) -> str:
    state.settings.ai_enabled = False
    state.settings.ai_provider = "off"
    return "AI disabled. Nothing you say will be sent to an AI."


def cmd_ai_model(state: JarvisState, args: list[str]) -> str:
    if not args:
        return f"Current AI model: {state.settings.ai_model}"
    state.settings.ai_model = args[0]
    return f"AI model set to {args[0]}."


# ── §11.16  Miscellaneous / Fun ───────────────────────────────────────────────

def cmd_joke(state: JarvisState, args: list[str]) -> str:
    jokes = [
        "Why do programmers prefer dark mode? Because light attracts bugs!",
        "How many programmers does it take to change a light bulb? None — that's a hardware problem.",
        'A SQL query walks into a bar, walks up to two tables and asks: "Can I join you?"',
        "Why did the developer go broke? Because he used up all his cache.",
        "There are 10 types of people in the world: those who understand binary and those who don't.",
        "Why do Java developers wear glasses? Because they don't see sharp.",
        "A computer scientist sees a glass half full and says it has excess capacity.",
        "Real programmers count from zero.",
        "Why was the computer cold? It left its Windows open.",
        "I would tell you a UDP joke but you might not get it.",
    ]
    import random
    return random.choice(jokes)


def cmd_flip_coin(state: JarvisState, args: list[str]) -> str:
    import random
    return f"The coin landed on: {'Heads' if random.random() < 0.5 else 'Tails'}!"


def cmd_roll_dice(state: JarvisState, args: list[str]) -> str:
    import random
    sides = max(2, int(args[0])) if args and args[0].isdigit() else 6
    result = random.randint(1, sides)
    return f"Rolled a d{sides}: {result}."


def cmd_random_number(state: JarvisState, args: list[str]) -> str:
    import random
    nums = [int(a) for a in args if a.isdigit()]
    lo, hi = sorted(nums[:2]) if len(nums) >= 2 else (1, 100)
    return f"Random number between {lo} and {hi}: {random.randint(lo, hi)}."


def cmd_word_of_the_day(state: JarvisState, args: list[str]) -> str:
    words = [
        ("ephemeral", "adj.", "lasting for a very short time"),
        ("sonder", "n.", "the realisation that each passerby has a life as vivid as one's own"),
        ("resilient", "adj.", "able to withstand or recover quickly from difficult conditions"),
        ("serendipity", "n.", "the occurrence of events by chance in a happy way"),
        ("eloquent", "adj.", "fluent or persuasive in speaking or writing"),
        ("perspicacious", "adj.", "having a ready insight; shrewd"),
        ("mellifluous", "adj.", "sweet or musical; pleasant to hear"),
        ("zealous", "adj.", "having or showing great energy or enthusiasm"),
    ]
    import random
    word, pos, defn = random.choice(words)
    return f'Word of the day: "{word}" ({pos}) — {defn}.'


def cmd_ping(state: JarvisState, args: list[str]) -> str:
    return f"Pong! I'm alive and listening. Time: {_now_str()}."


def cmd_status(state: JarvisState, args: list[str]) -> str:
    muted_str = " [MUTED]" if state.muted else ""
    ai_str = " [AI OFF]" if state.settings.ai_provider == "off" else ""
    return (
        f"{state.settings.assistant_name} is running{muted_str}{ai_str}. "
        f"Volume: {state.volume * 100:.0f}%. "
        f"Commands: {len(state.commands)}. "
        f"History: {len(state.history)} entries."
    )


def cmd_version(state: JarvisState, args: list[str]) -> str:
    return (
        f"{state.settings.assistant_name} v1.0.0  |  "
        f"Python {sys.version.split()[0]}  |  "
        f"Platform: {platform.platform()}"
    )


def cmd_clear_screen(state: JarvisState, args: list[str]) -> str:
    os.system("cls" if IS_WINDOWS else "clear")
    return ""


def cmd_think(state: JarvisState, args: list[str]) -> str:
    """Fallback: if AI is on, pass to AI; otherwise give stock response."""
    if state.settings.ai_enabled:
        return cmd_ask_ai(state, args)
    return (
        f'You asked: "{" ".join(args)}". '
        "I'm not sure how to answer that specifically. "
        "Try enabling AI for open-ended questions."
    )


# ── §11.17  System / OS-specific ─────────────────────────────────────────────

def cmd_open_settings(state: JarvisState, args: list[str]) -> str:
    if _open_settings_app():
        label = {
            "Windows": "Windows Settings",
            "Linux":   "System Settings",
            "Darwin":  "System Preferences",
        }.get(OS_NAME, "Settings")
        return f"Opening {label}."
    return f"Could not open settings on this {OS_NAME} configuration."


def cmd_open_store(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        subprocess.Popen("start ms-windows-store:", shell=True)
        return "Opening Microsoft Store."
    if IS_LINUX:
        for app in ("snap-store", "gnome-software", "plasma-discover"):
            if shutil.which(app):
                subprocess.Popen([app])
                return f"Opening {app}."
        _open_url("https://snapcraft.io/store")
        return "Opened Snap Store in browser."
    if IS_MACOS:
        subprocess.Popen(["open", "-a", "App Store"])
        return "Opening App Store."
    return f"No app store found on {OS_NAME}."


def cmd_run_command(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide a command to run."
    cmd_str = " ".join(args)
    rc, stdout, stderr = _run_shell(cmd_str)
    out = stdout or stderr or "(no output)"
    return f"Exit {rc}:\n{out[:500]}"


def cmd_ip_address(state: JarvisState, args: list[str]) -> str:
    return cmd_network_info(state, args)


def cmd_wifi_status(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, out, _ = _run_shell("netsh wlan show interfaces")
        if rc == 0 and out:
            return out[:600]
        return "No Wi-Fi interface found or Wi-Fi is off."
    if IS_LINUX:
        if shutil.which("nmcli"):
            rc, out, _ = _run_shell("nmcli device status")
            if rc == 0 and out:
                return out[:600]
        if shutil.which("iwconfig"):
            rc, out, _ = _run_shell("iwconfig 2>/dev/null | grep -v 'no wireless'")
            if rc == 0 and out:
                return out[:600]
        return "No Wi-Fi info available (install nmcli or iwconfig)."
    if IS_MACOS:
        airport = "/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport"
        if pathlib.Path(airport).exists():
            rc, out, _ = _run_shell(f"{airport} -I")
            if rc == 0 and out:
                return out[:600]
        rc, out, _ = _run_shell("networksetup -getairportnetwork en0 2>/dev/null")
        if rc == 0 and out:
            return out[:300]
    return f"Wi-Fi status not available on {OS_NAME}."


def cmd_bluetooth_devices(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, out, _ = _run_shell(
            'powershell "Get-PnpDevice -Class Bluetooth | '
            'Select-Object FriendlyName, Status | Format-Table -AutoSize"'
        )
        if rc == 0 and out:
            return out[:600]
    if IS_LINUX:
        if shutil.which("bluetoothctl"):
            rc, out, _ = _run_shell(
                "bluetoothctl devices 2>/dev/null | head -20"
            )
            if rc == 0 and out:
                return "Bluetooth devices:\n" + out[:600]
    if IS_MACOS:
        rc, out, _ = _run_shell(
            "system_profiler SPBluetoothDataType 2>/dev/null | grep -A2 'Device Name'"
        )
        if rc == 0 and out:
            return out[:600]
    return f"Could not retrieve Bluetooth devices on {OS_NAME}."


def cmd_installed_apps(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, out, _ = _run_shell(
            r'powershell "Get-ItemProperty HKLM:\Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall\* | Select-Object DisplayName | Format-Table -AutoSize | Select-Object -First 30"'
        )
        if rc == 0 and out:
            return "Installed programs (sample):\n" + out[:800]
        return "Could not retrieve installed apps."
    if IS_LINUX:
        if shutil.which("dpkg"):
            rc, out, _ = _run_shell(
                "dpkg --get-selections | grep -v deinstall | head -30"
            )
            if rc == 0 and out:
                return "Installed packages (sample):\n" + out[:800]
        if shutil.which("rpm"):
            rc, out, _ = _run_shell("rpm -qa | head -30")
            if rc == 0 and out:
                return "Installed packages (sample):\n" + out[:800]
        if shutil.which("pacman"):
            rc, out, _ = _run_shell("pacman -Q | head -30")
            if rc == 0 and out:
                return "Installed packages (sample):\n" + out[:800]
        return "Could not retrieve installed packages."
    if IS_MACOS:
        rc, out, _ = _run_shell(
            "ls /Applications | head -30"
        )
        if rc == 0 and out:
            return "Installed apps (sample):\n" + out[:800]
    return f"Installed apps not available on {OS_NAME}."


def cmd_system_update(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        subprocess.Popen("start ms-settings:windowsupdate", shell=True)
        return "Opening Windows Update."
    if IS_LINUX:
        if shutil.which("gnome-software"):
            subprocess.Popen(["gnome-software", "--mode=updates"])
            return "Opening GNOME Software updates."
        if shutil.which("apt"):
            rc, out, _ = _run_shell(
                "apt list --upgradable 2>/dev/null | tail -n +2 | head -20"
            )
            count = len(out.splitlines()) if out else 0
            return (
                f"{count} package(s) upgradable. "
                "Run: sudo apt update && sudo apt upgrade"
            )
    if IS_MACOS:
        rc, out, _ = _run_shell("softwareupdate -l 2>&1 | head -20")
        if rc == 0 and out:
            return "macOS updates:\n" + out[:500]
    return f"System update not available on {OS_NAME}."


# ── §11.18  Clipboard & Text tools ───────────────────────────────────────────

def cmd_word_count(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste()
    except Exception:
        text = " ".join(args)
    if not text:
        return "Clipboard is empty and no text provided."
    words = len(text.split())
    chars = len(text)
    lines = text.count("\n") + 1
    return f"Words: {words}  |  Characters: {chars}  |  Lines: {lines}"


def cmd_uppercase(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste() if not args else " ".join(args)
        result = text.upper()
        pyperclip.copy(result)
        return f"Uppercased and copied: {result[:80]}"
    except Exception as exc:
        return f"Error: {friendly_error(exc)}."


def cmd_lowercase(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste() if not args else " ".join(args)
        result = text.lower()
        pyperclip.copy(result)
        return f"Lowercased and copied: {result[:80]}"
    except Exception as exc:
        return f"Error: {friendly_error(exc)}."


# ── §11.19  Reminders ────────────────────────────────────────────────────────

_REMINDERS_FILE = data_file("reminders.json")


def _load_reminders() -> list[dict]:
    """Load reminders from disk (cold path only)."""
    good = []
    for r in load_json(_REMINDERS_FILE, [], "reminders"):
        try:
            datetime.datetime.fromisoformat(r["time"])
            good.append({"fired": False, "repeat": None, **r, "id": int(r["id"]),
                         "message": str(r["message"])})
        except (KeyError, TypeError, ValueError) as exc:
            # One unusable entry must not stop all the others from firing
            log.error("Skipping an unreadable reminder %r: %s", r, exc)
    return good


def _save_reminders(reminders: list[dict]) -> None:
    save_json(_REMINDERS_FILE, [r for r in reminders if not r["fired"]])


def _get_reminders(state: "JarvisState") -> list[dict]:
    """Return in-memory reminder cache, loading from disk once."""
    if not state._reminders_loaded:
        state._reminders_cache = _load_reminders()
        state._reminders_loaded = True
    return state._reminders_cache


def _put_reminders(state: "JarvisState", reminders: list[dict]) -> None:
    """Update in-memory cache and flush to disk."""
    state._reminders_cache = reminders
    state._reminders_loaded = True
    _save_reminders(reminders)


def _parse_reminder_time(text: str) -> datetime.datetime | None:
    """The moment described by `text`, or None. See when.py."""
    return parse_when(text, datetime.datetime.now()).time


_REPEAT_WORDS = {"daily": "every day", "weekdays": "every weekday"}


def _spoken_day(t: datetime.datetime) -> str:
    """" on Friday", " on Sunday 31 January", or "" for today."""
    days = (t.date() - datetime.date.today()).days
    if days == 0:
        return ""
    if days == 1:
        return " tomorrow"
    return f" on {t:%A}" if 0 < days < 7 else f" on {t:%A} {t.day} {t:%B}"


def _finalize_reminder(
    state: JarvisState, message: str, target: datetime.datetime, repeat: str | None = None,
) -> str:
    """Shared by cmd_reminder_set and its ClarificationNeeded resume path."""
    if target <= datetime.datetime.now():
        return "That time has already passed, so I didn't set the reminder."
    with state.reminders_lock:
        reminders = _get_reminders(state)
        rid = max((r["id"] for r in reminders), default=0) + 1
        reminders.append({"id": rid, "message": message, "time": target.isoformat(),
                          "repeat": repeat, "fired": False})
        _put_reminders(state, reminders)

    if repeat:
        how_often = _REPEAT_WORDS.get(repeat, f"every {target:%A}")
        return f"Reminder #{rid} set for {target:%I:%M %p} {how_often}: {message}."
    return f"Reminder #{rid} set for {target:%I:%M %p}{_spoken_day(target)}: {message}."


def cmd_reminder_set(state: JarvisState, args: list[str]) -> str:
    """
    Set a reminder. Examples:
      remind me to call John at 3pm
      set a reminder for 2:25 pm to take medication
      remind me every weekday at 8 to take my pills

    If no time can be found, asks for one (see ClarificationNeeded). What to
    remind of is captured in the closure below, so the answer only has to be
    understood as a time.
    """
    when = parse_when(" ".join(args), datetime.datetime.now())
    message = re.sub(r"^(?:(?:me|to|about|that|for|please)\s+)+", "", when.rest + " ").strip(" ,.")
    message = message or "your reminder"
    if when.time is None:
        def _resume(state: JarvisState, answer: str) -> str:
            later = parse_when(answer, datetime.datetime.now())
            if later.time is None:
                return (
                    "I still couldn't parse a time — I've dropped that "
                    "reminder. Try again with something like 'remind me "
                    "to stretch in 30 minutes'."
                )
            return _finalize_reminder(state, message, later.time, later.repeat or when.repeat)

        prompt_subject = f" to {message}" if message != "your reminder" else ""
        raise ClarificationNeeded(
            f"What time should I remind you{prompt_subject}? "
            "For example: '3pm' or 'in 30 minutes'.",
            resume=_resume,
        )
    return _finalize_reminder(state, message, when.time, when.repeat)


def upcoming_reminders(state: JarvisState) -> list[dict]:
    with state.reminders_lock:
        return sorted((dict(r) for r in _get_reminders(state) if not r["fired"]),
                      key=lambda r: r["time"])


def cmd_reminder_list(state: JarvisState, args: list[str]) -> str:
    active = upcoming_reminders(state)
    if not active:
        return "You have no active reminders."
    lines = [f"You have {len(active)} active reminder{'s' if len(active) != 1 else ''}:"]
    for r in active:
        t = datetime.datetime.fromisoformat(r["time"])
        if r.get("repeat"):
            when = f"{t:%I:%M %p} " + _REPEAT_WORDS.get(r["repeat"], f"every {t:%A}")
        else:
            when = f"{t:%I:%M %p}{_spoken_day(t) or ' today'}"
        lines.append(f"  #{r['id']} [{when}]: {r['message']}")
    return "\n".join(lines)


def cmd_reminder_cancel(state: JarvisState, args: list[str]) -> str:
    with state.reminders_lock:
        reminders = _get_reminders(state)
        if args and args[0].isdigit():
            rid = int(args[0])
            before = len([r for r in reminders if not r["fired"]])
            for r in reminders:
                if r["id"] == rid:
                    r["fired"] = True
            after = len([r for r in reminders if not r["fired"]])
            _put_reminders(state, reminders)
            if before > after:
                return f"Reminder #{rid} cancelled."
            return f"Reminder #{rid} not found."
        # Cancel all
        count = sum(1 for r in reminders if not r["fired"])
        for r in reminders:
            r["fired"] = True
        _put_reminders(state, reminders)
        return f"Cancelled {count} reminder(s)."


# ── §11.20  Weather (live via wttr.in) ───────────────────────────────────────

def cmd_weather_now(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    place = " ".join(args) or state.settings.home_location
    location = urllib.parse.quote(place)
    try:
        url = f"https://wttr.in/{location}?format=j1"
        r = requests.get(url, timeout=state.settings.http_timeout)
        r.raise_for_status()
        d = r.json()
        cur = d["current_condition"][0]
        area = d["nearest_area"][0]
        city = area["areaName"][0]["value"]
        country = area["country"][0]["value"]
        desc = cur["weatherDesc"][0]["value"]
        temp_c = cur["temp_C"]
        temp_f = cur["temp_F"]
        feels_c = cur["FeelsLikeC"]
        humidity = cur["humidity"]
        wind_kmph = cur["windspeedKmph"]
        return (
            f"Weather in {city}, {country}: {desc}. "
            f"Temperature {temp_f}°F ({temp_c}°C), feels like {feels_c}°C. "
            f"Humidity {humidity}%, wind {wind_kmph} km/h."
        )
    except Exception as exc:
        return f"Could not fetch weather: {friendly_error(exc)}."


def cmd_weather_forecast(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    place = " ".join(args) or state.settings.home_location
    location = urllib.parse.quote(place)
    try:
        url = f"https://wttr.in/{location}?format=j1"
        r = requests.get(url, timeout=state.settings.http_timeout)
        r.raise_for_status()
        d = r.json()
        area = d["nearest_area"][0]
        city = area["areaName"][0]["value"]
        lines = [f"3-day forecast for {city}:"]
        for day in d["weather"][:3]:
            date_str = day["date"]
            desc = day["hourly"][4]["weatherDesc"][0]["value"]
            max_f = day["maxtempF"]
            min_f = day["mintempF"]
            lines.append(f"  {date_str}: {desc}, {min_f}–{max_f}°F")
        return "\n".join(lines)
    except Exception as exc:
        return f"Could not fetch forecast: {friendly_error(exc)}."


# ── §11.21  Quick info lookups ────────────────────────────────────────────────

def cmd_define(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "What word should I define?"
    word = args[0].lower()
    try:
        r = requests.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}",
            timeout=state.settings.http_timeout,
        )
        if r.status_code == 404:
            return f'No definition found for "{word}".'
        r.raise_for_status()
        data = r.json()[0]
        meanings = data.get("meanings", [])
        if not meanings:
            return f'No definition found for "{word}".'
        m = meanings[0]
        pos = m.get("partOfSpeech", "")
        defs = m.get("definitions", [])
        defn = defs[0].get("definition", "") if defs else ""
        example = defs[0].get("example", "") if defs else ""
        result = f"{word} ({pos}): {defn}"
        if example:
            result += f" — e.g. {example}"
        return result
    except Exception as exc:
        return f"Dictionary lookup failed: {friendly_error(exc)}."


def cmd_synonym(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Which word do you need synonyms for?"
    word = args[0].lower()
    try:
        r = requests.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}",
            timeout=state.settings.http_timeout,
        )
        r.raise_for_status()
        data = r.json()[0]
        syns: list[str] = []
        for m in data.get("meanings", []):
            syns.extend(m.get("synonyms", []))
            for d in m.get("definitions", []):
                syns.extend(d.get("synonyms", []))
        syns = list(dict.fromkeys(syns))[:10]
        if not syns:
            return f'No synonyms found for "{word}".'
        return f'Synonyms for "{word}": {", ".join(syns)}'
    except Exception as exc:
        return f"Synonym lookup failed: {friendly_error(exc)}."


def cmd_stock(state: JarvisState, args: list[str]) -> str:
    if not args:
        return "Please provide a stock ticker. Example: stock price AAPL"
    ticker = args[0].upper()
    try:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?interval=1d&range=1d"
        r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"},
                         timeout=state.settings.http_timeout)
        r.raise_for_status()
        meta = r.json()["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice", 0)
        prev = meta.get("chartPreviousClose", price)
        change = price - prev
        pct = (change / prev * 100) if prev else 0
        currency = meta.get("currency", "USD")
        direction = "▲" if change >= 0 else "▼"
        return (
            f"{ticker}: {price:.2f} {currency} "
            f"{direction} {abs(change):.2f} ({abs(pct):.2f}%) today."
        )
    except Exception as exc:
        return f"Could not fetch stock data for {ticker}: {friendly_error(exc)}."


def cmd_crypto(state: JarvisState, args: list[str]) -> str:
    coins = {
        "bitcoin": "bitcoin", "btc": "bitcoin",
        "ethereum": "ethereum", "eth": "ethereum",
        "solana": "solana", "sol": "solana",
        "cardano": "cardano", "ada": "cardano",
        "dogecoin": "dogecoin", "doge": "dogecoin",
        "xrp": "ripple", "ripple": "ripple",
        "litecoin": "litecoin", "ltc": "litecoin",
    }
    if not args:
        return "Which coin? Example: crypto price bitcoin"
    query = " ".join(args).lower()
    coin_id = coins.get(query, query)
    try:
        r = requests.get(
            f"https://api.coingecko.com/api/v3/simple/price"
            f"?ids={coin_id}&vs_currencies=usd&include_24hr_change=true",
            timeout=state.settings.http_timeout,
        )
        r.raise_for_status()
        data = r.json()
        if coin_id not in data:
            return f'Coin "{query}" not found. Try the full name like "bitcoin".'
        price = data[coin_id]["usd"]
        change = data[coin_id].get("usd_24h_change", 0)
        direction = "▲" if change >= 0 else "▼"
        return f"{query.capitalize()}: ${price:,.2f} {direction} {abs(change):.2f}% in 24h."
    except Exception as exc:
        return f"Could not fetch crypto price: {friendly_error(exc)}."


def cmd_ip_lookup(state: JarvisState, args: list[str]) -> str:
    try:
        ip = requests.get("https://api.ipify.org?format=json",
                          timeout=state.settings.http_timeout).json()["ip"]
        geo = requests.get(f"https://ipapi.co/{ip}/json/",
                           timeout=state.settings.http_timeout).json()
        city = geo.get("city", "")
        region = geo.get("region", "")
        country = geo.get("country_name", "")
        return f"Your public IP is {ip} — {city}, {region}, {country}."
    except Exception as exc:
        return f"IP lookup failed: {friendly_error(exc)}."


def cmd_speedtest(state: JarvisState, args: list[str]) -> str:
    _open_url("https://fast.com")
    return "Opening Fast.com speed test."


def cmd_qr_code(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    text = " ".join(args) if args else pyperclip.paste()
    if not text:
        return "Provide text or a URL. Example: qr code https://example.com"
    _open_url(f"https://api.qrserver.com/v1/create-qr-code/?data={urllib.parse.quote(text)}&size=300x300")
    return f"Opened QR code for: {text[:60]}"


# ── §11.22  Productivity & text tools ────────────────────────────────────────

def cmd_summarise_clipboard(state: JarvisState, args: list[str]) -> str:
    try:
        text = pyperclip.paste()
    except Exception:
        return "Could not read clipboard."
    if not text.strip():
        return "Clipboard is empty."
    words = len(text.split())
    if state.settings.ai_enabled and words > 20:
        return cmd_ask_ai(state, [f"Summarise this in 2-3 sentences: {text[:2000]}"])
    sentences = [s.strip() for s in re.split(r"[.!?]+", text) if s.strip()]
    preview = sentences[0][:120] if sentences else text[:120]
    return f"{words} words. Starts: \"{preview}…\""


def cmd_generate_password(state: JarvisState, args: list[str]) -> str:
    import random, string
    length = int(args[0]) if args and args[0].isdigit() else 16
    length = max(8, min(64, length))
    chars = string.ascii_letters + string.digits + "!@#$%^&*"
    password = "".join(random.SystemRandom().choice(chars) for _ in range(length))
    pyperclip.copy(password)
    return f"Generated {length}-char password and copied to clipboard."


def cmd_uuid_generate(state: JarvisState, args: list[str]) -> str:
    new_id = str(uuid.uuid4())
    pyperclip.copy(new_id)
    return f"UUID copied: {new_id}"


def cmd_title_case(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args) if args else pyperclip.paste()
    result = text.title()
    pyperclip.copy(result)
    return f"Title cased: {result[:80]}"


def cmd_encode_url(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    text = " ".join(args) if args else pyperclip.paste()
    result = urllib.parse.quote(text)
    pyperclip.copy(result)
    return f"URL-encoded and copied: {result[:80]}"


def cmd_decode_url(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    text = " ".join(args) if args else pyperclip.paste()
    result = urllib.parse.unquote(text)
    pyperclip.copy(result)
    return f"URL-decoded and copied: {result[:80]}"


# ── §11.23  System display & power ───────────────────────────────────────────

def cmd_brightness_up(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, _, _ = _run_shell(
            'powershell "$b=(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightness).CurrentBrightness;'
            '(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,[math]::Min(100,$b+10))"'
        )
        return "Brightness increased." if rc == 0 else "Brightness control unavailable (external monitor?)."
    if IS_LINUX and shutil.which("brightnessctl"):
        _run_shell("brightnessctl set +10%")
        return "Brightness increased."
    if IS_MACOS:
        _run_shell("osascript -e \"tell application 'System Events' to key code 144\"")
        return "Brightness increased."
    return "Brightness control not available on this display."


def cmd_brightness_down(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        rc, _, _ = _run_shell(
            'powershell "$b=(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightness).CurrentBrightness;'
            '(Get-WmiObject -Ns root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,[math]::Max(0,$b-10))"'
        )
        return "Brightness decreased." if rc == 0 else "Brightness control unavailable (external monitor?)."
    if IS_LINUX and shutil.which("brightnessctl"):
        _run_shell("brightnessctl set 10%-")
        return "Brightness decreased."
    if IS_MACOS:
        _run_shell("osascript -e \"tell application 'System Events' to key code 145\"")
        return "Brightness decreased."
    return "Brightness control not available on this display."


def cmd_screen_off(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        if shutil.which("nircmd"):
            os.system("nircmd monitor off")
        else:
            _run_shell("powershell -Command \"(New-Object -ComObject Shell.Application).ToggleDesktop()\"  | Out-Null")
        return "Screen turned off."
    if IS_LINUX and shutil.which("xset"):
        _run_shell("xset dpms force off")
        return "Screen turned off."
    if IS_MACOS:
        _run_shell("pmset displaysleepnow")
        return "Screen turned off."
    return "Screen off not available on this platform."


def cmd_do_not_disturb(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        subprocess.Popen("start ms-settings:notifications", shell=True)
        return "Opening Notification settings — enable Focus Assist for Do Not Disturb."
    if IS_MACOS:
        _run_shell("shortcuts run 'Do Not Disturb Toggle'")
        return "Toggled Do Not Disturb."
    return "Do Not Disturb not directly controllable on this platform."


# ── §11.24  Window & workspace management ────────────────────────────────────

def cmd_snap_left(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "left")
        return "Window snapped left."
    if IS_LINUX and _HAS_WMCTRL:
        _run_shell("wmctrl -r :ACTIVE: -e 0,0,0,960,1080")
        return "Window moved left."
    return "Snap left not available on this platform."


def cmd_snap_right(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "right")
        return "Window snapped right."
    if IS_LINUX and _HAS_WMCTRL:
        _run_shell("wmctrl -r :ACTIVE: -e 0,960,0,960,1080")
        return "Window moved right."
    return "Snap right not available on this platform."


def cmd_new_virtual_desktop(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "ctrl", "d")
        return "New virtual desktop created."
    return "Virtual desktop creation not available on this platform."


def cmd_next_desktop(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "ctrl", "right")
        return "Switched to next desktop."
    if IS_LINUX and _HAS_XDOTOOL:
        _run_shell("xdotool set_desktop --relative 1")
        return "Switched to next desktop."
    return "Desktop switching not available on this platform."


def cmd_prev_desktop(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "ctrl", "left")
        return "Switched to previous desktop."
    if IS_LINUX and _HAS_XDOTOOL:
        _run_shell("xdotool set_desktop --relative -- -1")
        return "Switched to previous desktop."
    return "Desktop switching not available on this platform."


def cmd_task_view(state: JarvisState, args: list[str]) -> str:
    if IS_WINDOWS:
        _hotkey("win", "tab")
        return "Opened Task View."
    return "Task view not available on this platform."


# ── §11.25  File shortcuts ────────────────────────────────────────────────────

def cmd_open_downloads(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Downloads"
    return "Opened Downloads." if _open_path(p) else "Downloads folder not found."


def cmd_open_documents(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Documents"
    return "Opened Documents." if _open_path(p) else "Documents folder not found."


def cmd_open_desktop_folder(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Desktop"
    return "Opened Desktop folder." if _open_path(p) else "Desktop folder not found."


def cmd_open_pictures(state: JarvisState, args: list[str]) -> str:
    p = pathlib.Path.home() / "Pictures"
    return "Opened Pictures." if _open_path(p) else "Pictures folder not found."


def cmd_recent_files(state: JarvisState, args: list[str]) -> str:
    dirs = [pathlib.Path.home() / d for d in ("Desktop", "Documents", "Downloads")]
    files: list[tuple[float, pathlib.Path]] = []
    for d in dirs:
        if d.exists():
            for f in d.iterdir():
                if f.is_file():
                    files.append((f.stat().st_mtime, f))
    files.sort(reverse=True)
    if not files:
        return "No recent files found."
    lines = ["Recent files:"]
    for mtime, f in files[:10]:
        dt = datetime.datetime.fromtimestamp(mtime).strftime("%m/%d %H:%M")
        lines.append(f"  [{dt}] {f.name}")
    return "\n".join(lines)


def cmd_copy_path(state: JarvisState, args: list[str]) -> str:
    cwd = str(pathlib.Path.cwd())
    pyperclip.copy(cwd)
    return f"Copied path: {cwd}"


# ── §11.26  Communication ─────────────────────────────────────────────────────

def cmd_email_compose(state: JarvisState, args: list[str]) -> str:
    import urllib.parse
    subject = " ".join(args)
    mailto = f"mailto:?subject={urllib.parse.quote(subject)}"
    try:
        if IS_WINDOWS:
            os.startfile(mailto)  # type: ignore[attr-defined]
        elif IS_MACOS:
            subprocess.Popen(["open", mailto])
        else:
            subprocess.Popen(["xdg-open", mailto])
        return f"Opening email composer{': ' + subject if subject else ''}."
    except Exception as exc:
        return f"Could not open email client: {friendly_error(exc)}."


# ── §11.27  Math (extended) ───────────────────────────────────────────────────

def cmd_percentage(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    m = re.search(r"([\d.]+)\s*%?\s*(?:percent)?\s*of\s*([\d.]+)", text, re.I)
    if m:
        pct, total = float(m.group(1)), float(m.group(2))
        return f"{pct}% of {total} = {pct * total / 100:.4g}"
    m = re.search(r"([\d.]+)\s*(?:out\s*of|of|/)\s*([\d.]+)", text, re.I)
    if m:
        part, total = float(m.group(1)), float(m.group(2))
        pct = part / total * 100 if total else 0
        return f"{part} out of {total} = {pct:.2f}%"
    return "Try: '15 percent of 200' or '45 out of 300'"


def cmd_prime_check(state: JarvisState, args: list[str]) -> str:
    nums = [a for a in args if a.isdigit()]
    if not nums:
        return "Please provide a number. Example: is 17 prime"
    n = int(nums[0])
    if n < 2:
        return f"{n} is not prime."
    if n > 10 ** 12:
        return "That number is too big for me to check."
    for i in range(2, int(n ** 0.5) + 1):
        if n % i == 0:
            return f"{n} is not prime ({n} = {i} × {n // i})."
    return f"{n} is prime."


def cmd_factorial(state: JarvisState, args: list[str]) -> str:
    nums = [a for a in args if a.isdigit()]
    if not nums:
        return "Please provide a number. Example: factorial 10"
    n = int(nums[0])
    if n > 170:
        return f"The factorial of {n} is too big for me."
    if n > 20:
        return f"{n}! = about {float(math.factorial(n)):.4g}"
    return f"{n}! = {math.factorial(n)}"


def cmd_square_root(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    m = re.search(r"([\d.]+)", text)
    if not m:
        return "Please provide a number."
    n = float(m.group(1))
    result = math.sqrt(n)
    return f"√{n} = {result:.6g}"


def cmd_power(state: JarvisState, args: list[str]) -> str:
    text = " ".join(args)
    m = re.search(r"([\d.]+)\s*(?:to the power of|raised to|\*\*|\^)\s*([\d.]+)", text, re.I)
    if m:
        try:
            power = _bounded_power(float(m.group(1)), float(m.group(2)))
        except OverflowError:
            return "That number is too big for me."
        return f"{m.group(1)}^{m.group(2)} = {power:.6g}"
    m = re.search(r"([\d.]+)\s+squared", text, re.I)
    if m:
        n = float(m.group(1))
        return f"{n}² = {n ** 2:.6g}"
    m = re.search(r"([\d.]+)\s+cubed", text, re.I)
    if m:
        n = float(m.group(1))
        return f"{n}³ = {n ** 3:.6g}"
    return "Try: '2 to the power of 10', '5 squared', '3 cubed'"


# ── §11.28  Fun & entertainment ───────────────────────────────────────────────

def cmd_quote(state: JarvisState, args: list[str]) -> str:
    try:
        r = requests.get("https://zenquotes.io/api/random",
                         timeout=state.settings.http_timeout)
        data = r.json()[0]
        return f'"{data["q"]}" — {data["a"]}'
    except Exception:
        import random
        quotes = [
            ("The best way to predict the future is to create it.", "Peter Drucker"),
            ("In the middle of difficulty lies opportunity.", "Albert Einstein"),
            ("The only way to do great work is to love what you do.", "Steve Jobs"),
        ]
        q, a = random.choice(quotes)
        return f'"{q}" — {a}'


def cmd_fun_fact(state: JarvisState, args: list[str]) -> str:
    try:
        r = requests.get("https://uselessfacts.jsph.pl/api/v2/facts/random?language=en",
                         timeout=state.settings.http_timeout)
        return r.json()["text"]
    except Exception:
        import random
        return random.choice([
            "Honey never spoils — archaeologists found 3,000-year-old honey in Egyptian tombs.",
            "A group of flamingos is called a flamboyance.",
            "Octopuses have three hearts and blue blood.",
            "Bananas are technically berries, but strawberries are not.",
        ])


def cmd_magic_8ball(state: JarvisState, args: list[str]) -> str:
    import random
    responses = [
        "It is certain.", "Without a doubt.", "Yes, definitely.",
        "You may rely on it.", "Most likely.", "Outlook good.",
        "Reply hazy, try again.", "Ask again later.", "Cannot predict now.",
        "Don't count on it.", "My reply is no.", "Very doubtful.",
    ]
    return f"🎱 {random.choice(responses)}"


def cmd_rock_paper_scissors(state: JarvisState, args: list[str]) -> str:
    import random
    choices = ["rock", "paper", "scissors"]
    wins = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
    player_choices = [a for a in args if a.lower() in choices]
    if not player_choices:
        return "Choose rock, paper, or scissors. Example: rock paper scissors rock"
    player = player_choices[0].lower()
    jarvis = random.choice(choices)
    if player == jarvis:
        result = "Tie!"
    elif wins[player] == jarvis:
        result = "You win!"
    else:
        result = "Jarvis wins!"
    return f"You: {player} | Jarvis: {jarvis} → {result}"


def cmd_countdown(state: JarvisState, args: list[str]) -> str:
    nums = [a for a in args if a.isdigit()]
    n = min(int(nums[0]), 60) if nums else 10
    return f"Countdown: {', '.join(str(i) for i in range(n, 0, -1))}, go!"
