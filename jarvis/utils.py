"""Small, dependency-light helper functions used throughout the command
implementations: time/date formatting, OS-level actions (volume, power,
window management), and platform-specific automation shims.

Every public helper here is prefixed with an underscore -- by
convention these are implementation details of the ``commands``
package, not part of the public API -- so they are re-exported
explicitly via __all__ rather than relying on ``import *`` defaults.
"""
from __future__ import annotations

from .deps import *  # noqa: F401,F403 -- see deps.py module docstring
from .deps import (
    os, sys, re, shutil, socket, subprocess, pathlib, platform, datetime, time,
    log, IS_WINDOWS, IS_LINUX, IS_MACOS, _HAS_WIN32, _HAS_WMCTRL, _HAS_XDOTOOL,
    _HAS_OSASCRIPT, win32api, win32con, win32gui, win32process, pyautogui,
)


def _now_str() -> str:
    return datetime.datetime.now().strftime("%I:%M %p")


def _date_str() -> str:
    return datetime.datetime.now().strftime("%A, %B %d, %Y")


def _yes_no(prompt: str) -> bool:
    return input(f"{prompt} [y/N]: ").strip().lower() in ("y", "yes")


def _bytes_to_human(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024  # type: ignore[assignment]
    return f"{n:.1f} PB"


def _duration_to_seconds(text: str) -> int | None:
    """Parse "5 minutes", "30 seconds", "1 hour 30 minutes" etc."""
    return parse_spoken_duration(text)[0]


_UNITS = {"zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
          "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
          "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}
_NUM = (
    r"(?:\d+(?:\.\d+)?"
    r"|(?:(?:a|one|two|three) )?hundred"
    r"|(?:" + "|".join(_TENS) + r")(?: (?:one|two|three|four|five|six|seven|eight|nine)\b)?"
    r"|(?:" + "|".join(sorted(_UNITS, key=len, reverse=True)) + r")\b)"
)
_DURATION_PART = re.compile(
    rf"\b(?P<num>{_NUM})(?P<half1> and a half)?\s*"
    r"(?P<unit>hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b"
    r"(?P<half2> and a half)?"
)


def _number_value(text: str) -> float:
    if text[0].isdigit():
        return float(text)
    if text.endswith("hundred"):
        return 100 * _UNITS.get(text.split()[0], 1)
    return sum(_TENS.get(w, _UNITS.get(w, 0)) for w in text.split())


def _plain_duration(text: str) -> str:
    text = re.sub(r"[-,]", " ", text.lower())
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\bhalf an? hour\b", "30 minutes", text)
    return re.sub(r"\b(?:a )?quarter of an hour\b", "15 minutes", text)


def strip_duration(text: str) -> str:
    """`text` without its duration: "10 minutes for the pasta" -> "for the pasta"."""
    rest = _DURATION_PART.sub("\0", _plain_duration(text))
    rest = re.sub(r"\0(?:\s*(?:and\s*)?\0)*", " ", rest)
    return re.sub(r"\s+", " ", rest).strip()


def parse_spoken_duration(text: str) -> tuple[int | None, bool]:
    """
    Parse a duration the way people say it ("ten minutes", "an hour and a
    half", "1.5 hours"). Returns (seconds, whole_text_understood); seconds is
    None when there is no duration at all. The flag lets a caller tell
    "10 minutes" from "10 minutes to check the oven", where something the
    user said would otherwise be dropped silently.
    """
    text = _plain_duration(text)
    total = 0.0
    found = False
    for m in _DURATION_PART.finditer(text):
        unit = {"h": 3600, "m": 60, "s": 1}[m.group("unit")[0]]
        value = _number_value(m.group("num"))
        if m.group("half1") or m.group("half2"):
            value += 0.5
        total += value * unit
        found = True
    if not found:
        return None, False
    leftover = _DURATION_PART.sub(" ", text)
    leftover = re.sub(r"\b(?:for|and|of)\b", " ", leftover)
    return round(total), not leftover.strip()


def spoken_duration(seconds: float) -> str:
    """5400 -> "1 hour and 30 minutes"."""
    seconds = max(0, round(seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    parts = [f"{n} {unit}{'s' if n != 1 else ''}"
             for n, unit in ((d, "day"), (h, "hour"), (m, "minute"), (sec, "second")) if n]
    if len(parts) > 2:
        parts = parts[:2]        # nobody needs the seconds of "2 hours and 5 minutes"
    return " and ".join(parts) or "0 seconds"


def friendly_error(exc: BaseException) -> str:
    """
    Why something failed, in words fit to be read aloud. Ends without a full
    stop so it can finish a sentence. The details go to the log.
    """
    log.warning("%s: %s", type(exc).__name__, exc)
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
        return "I can't get online right now"
    if isinstance(exc, requests.exceptions.HTTPError):
        return "that service isn't answering properly right now"
    if isinstance(exc, (requests.exceptions.RequestException, KeyError, IndexError)):
        return "I got an answer I couldn't make sense of"
    if isinstance(exc, pyperclip.PyperclipException):
        return "the clipboard isn't available on this computer"
    if isinstance(exc, FileNotFoundError):
        return "it isn't there"
    if isinstance(exc, PermissionError):
        return "I don't have permission"
    if isinstance(exc, OSError) and exc.errno == 28:
        return "the disk is full"
    return str(exc).split("\n")[0][:120].rstrip(". ") or type(exc).__name__


def _open_url(url: str) -> None:
    """Open a URL in the default browser, cross-platform."""
    try:
        if IS_LINUX:
            # xdg-open is the correct way on Linux; webbrowser often fails
            # in venv/terminal sessions because BROWSER isn't set.
            for opener in ("xdg-open", "sensible-browser", "x-www-browser"):
                if shutil.which(opener):
                    subprocess.Popen([opener, url],
                                     stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                    return
        # Windows / macOS / fallback
        import webbrowser
        webbrowser.open(url)
    except Exception as exc:
        log.warning("Could not open URL %s: %s", url, exc)


def _run_shell(cmd: str) -> tuple[int, str, str]:
    """Run a shell command; return (returncode, stdout, stderr)."""
    result = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, timeout=30
    )
    return result.returncode, result.stdout.strip(), result.stderr.strip()


def _find_executable(name: str) -> str | None:
    return shutil.which(name)


def _internet_reachable(host: str = "8.8.8.8", port: int = 53, timeout: int = 3) -> bool:
    try:
        socket.setdefaulttimeout(timeout)
        socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect((host, port))
        return True
    except Exception:
        return False


def _pyautogui_available() -> bool:
    """
    Returns True only if pyautogui imported successfully AND a display server
    is available. On Linux without X11/Wayland (e.g. headless, no .Xauthority)
    the module will have failed to import; we degrade gracefully instead of
    crashing.
    """
    if pyautogui is None:
        return False
    if IS_WINDOWS or IS_MACOS:
        return True
    # Linux: need DISPLAY (X11) or WAYLAND_DISPLAY + pynput backend
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        return True
    return False


def _hotkey(*keys: str) -> bool:
    """Cross-platform hotkey. Returns False if pyautogui unavailable."""
    if not _pyautogui_available():
        log.debug("Hotkey %s skipped — no display server.", keys)
        return False
    try:
        pyautogui.hotkey(*keys)
        return True
    except Exception as exc:
        log.debug("Hotkey %s failed: %s", keys, exc)
        return False


def _press(*keys: str) -> bool:
    """Cross-platform key press. Returns False if pyautogui unavailable."""
    if not _pyautogui_available():
        log.debug("Key press %s skipped — no display server.", keys)
        return False
    try:
        for k in keys:
            pyautogui.press(k)
        return True
    except Exception as exc:
        log.debug("Key press %s failed: %s", keys, exc)
        return False


def _take_screenshot(path: pathlib.Path) -> bool:
    """Take a screenshot cross-platform. Returns True on success."""
    try:
        if _pyautogui_available():
            img = pyautogui.screenshot()
            img.save(str(path))
            return True
        # Linux fallback: gnome-screenshot or scrot
        if IS_LINUX:
            for tool, args in (
                ("gnome-screenshot", ["-f", str(path)]),
                ("scrot", [str(path)]),
                ("import", ["-window", "root", str(path)]),   # imagemagick
            ):
                if shutil.which(tool):
                    rc, _, _ = _run_shell(f"{tool} " + " ".join(f'"{a}"' for a in args))
                    if rc == 0 and path.exists():
                        return True
    except Exception as exc:
        log.debug("Screenshot failed: %s", exc)
    return False


def _media_key(action: str) -> bool:
    """
    Send a media key cross-platform.
    action: play | pause | next | prev | stop | mute
    """
    try:
        if IS_WINDOWS or IS_MACOS:
            key_map = {
                "play": "playpause", "pause": "playpause",
                "next": "nexttrack", "prev": "prevtrack",
                "stop": "stop", "mute": "volumemute",
            }
            key = key_map.get(action)
            if key:
                return _press(key)
        if IS_LINUX:
            # Try playerctl (works with Spotify, VLC, browsers, etc.)
            if shutil.which("playerctl"):
                cmd_map = {
                    "play": "play-pause", "pause": "play-pause",
                    "next": "next", "prev": "previous", "stop": "stop",
                }
                cmd = cmd_map.get(action)
                if cmd:
                    rc, _, _ = _run_shell(f"playerctl {cmd}")
                    return rc == 0
            # Fallback: xdotool key
            if _HAS_XDOTOOL:
                xdo_map = {
                    "play": "XF86AudioPlay", "pause": "XF86AudioPause",
                    "next": "XF86AudioNext", "prev": "XF86AudioPrev",
                    "stop": "XF86AudioStop", "mute": "XF86AudioMute",
                }
                key = xdo_map.get(action)
                if key:
                    rc, _, _ = _run_shell(f"xdotool key {key}")
                    return rc == 0
    except Exception as exc:
        log.debug("Media key '%s' failed: %s", action, exc)
    return False


def _get_active_window_title() -> str:
    """Return the title of the foreground window, or '' if unavailable."""
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            return win32gui.GetWindowText(hwnd)
        if IS_LINUX and _HAS_XDOTOOL:
            rc, out, _ = _run_shell("xdotool getactivewindow getwindowname")
            if rc == 0:
                return out
        if IS_LINUX and _HAS_WMCTRL:
            rc, out, _ = _run_shell("wmctrl -l | grep -i active 2>/dev/null")
            # wmctrl has no direct "active window" query; xdotool is preferred.
        if IS_MACOS and _HAS_OSASCRIPT:
            script = (
                'tell application "System Events" to get name of '
                "first application process whose frontmost is true"
            )
            rc, out, _ = _run_shell(f"osascript -e '{script}'")
            if rc == 0:
                return out
    except Exception as exc:
        log.debug("Could not get active window title: %s", exc)
    return ""


def _system_volume_set(level: int) -> bool:
    """Set absolute system volume 0-100. Returns True on apparent success."""
    level = max(0, min(100, level))
    try:
        if IS_WINDOWS:
            nircmd = shutil.which("nircmd")
            if nircmd:
                os.system(f"nircmd setsysvolume {int(level * 655.35)}")
                return True
            # Fallback: PowerShell + Windows Core Audio via a tiny helper script
            ps_cmd = (
                "$wsh = New-Object -ComObject WScript.Shell; "
                f"1..50 | ForEach-Object {{ $wsh.SendKeys([char]174) }}; "
                f"1..{round(level / 2)} | ForEach-Object {{ $wsh.SendKeys([char]175) }}"
            )
            os.system(f'powershell -NoProfile -Command "{ps_cmd}"')
            return True
        if IS_LINUX:
            if shutil.which("pactl"):
                rc, _, _ = (_run_shell(f"pactl set-sink-volume @DEFAULT_SINK@ {level}%"))
                return rc == 0
            if shutil.which("amixer"):
                rc, _, _ = _run_shell(f"amixer set Master {level}%")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(f"osascript -e 'set volume output volume {level}'")
            return rc == 0
    except Exception as exc:
        log.debug("System volume set failed: %s", exc)
    return False


def _system_volume_step(direction: str, steps: int = 5) -> bool:
    """Nudge system volume up/down using media keys where possible."""
    try:
        if IS_WINDOWS:
            key = "volumeup" if direction == "up" else "volumedown"
            for _ in range(steps):
                pyautogui.press(key)
            return True
        if IS_LINUX and shutil.which("pactl"):
            sign = "+" if direction == "up" else "-"
            rc, _, _ = _run_shell(
                f"pactl set-sink-volume @DEFAULT_SINK@ {sign}{steps}%"
            )
            return rc == 0
        if IS_LINUX and shutil.which("amixer"):
            sign = "+" if direction == "up" else "-"
            rc, _, _ = _run_shell(f"amixer set Master {steps}%{sign}")
            return rc == 0
        if IS_MACOS:
            delta = steps if direction == "up" else -steps
            rc, _, _ = _run_shell(
                f"osascript -e 'set volume output volume "
                f"((output volume of (get volume settings)) + ({delta}))'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Volume step failed: %s", exc)
    return False


def _system_mute_toggle() -> bool:
    try:
        if IS_WINDOWS:
            pyautogui.press("volumemute")
            return True
        if IS_LINUX and shutil.which("pactl"):
            rc, _, _ = _run_shell("pactl set-sink-mute @DEFAULT_SINK@ toggle")
            return rc == 0
        if IS_LINUX and shutil.which("amixer"):
            rc, _, _ = _run_shell("amixer set Master toggle")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'set volume output muted "
                "(not (output muted of (get volume settings)))'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Mute toggle failed: %s", exc)
    return False


def _open_path(path: pathlib.Path) -> bool:
    """Open a file or folder with the OS-native file manager / default app."""
    try:
        if IS_WINDOWS:
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            opener = shutil.which("xdg-open")
            if opener:
                subprocess.Popen([opener, str(path)])
                return True
        if IS_MACOS:
            subprocess.Popen(["open", str(path)])
            return True
    except Exception as exc:
        log.debug("Could not open path %s: %s", path, exc)
    return False


def _lock_screen() -> bool:
    try:
        if IS_WINDOWS:
            ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            for cmd in (
                "loginctl lock-session",
                "xdg-screensaver lock",
                "gnome-screensaver-command --lock",
                "dm-tool lock",
            ):
                if shutil.which(cmd.split()[0]):
                    rc, _, _ = _run_shell(cmd)
                    if rc == 0:
                        return True
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"q\" using {control down, command down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Lock screen failed: %s", exc)
    return False


def _system_sleep() -> bool:
    try:
        if IS_WINDOWS:
            os.system("rundll32.exe powrprof.dll,SetSuspendState 0,1,0")
            return True
        if IS_LINUX:
            if shutil.which("systemctl"):
                rc, _, _ = _run_shell("systemctl suspend")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell("pmset sleepnow")
            return rc == 0
    except Exception as exc:
        log.debug("System sleep failed: %s", exc)
    return False


def _system_restart(delay_sec: int = 30) -> bool:
    try:
        if IS_WINDOWS:
            os.system(f"shutdown /r /t {delay_sec}")
            return True
        if IS_LINUX:
            mins = max(0, delay_sec // 60)
            if shutil.which("shutdown"):
                rc, _, _ = _run_shell(f"shutdown -r +{mins}")
                return rc == 0
            if shutil.which("systemctl"):
                rc, _, _ = _run_shell("systemctl reboot")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                f"osascript -e 'delay {delay_sec}' -e 'tell app \"System Events\" to restart'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("System restart failed: %s", exc)
    return False


def _system_shutdown(delay_sec: int = 60) -> bool:
    try:
        if IS_WINDOWS:
            os.system(f"shutdown /s /t {delay_sec}")
            return True
        if IS_LINUX:
            mins = max(0, delay_sec // 60)
            if shutil.which("shutdown"):
                rc, _, _ = _run_shell(f"shutdown -h +{mins}")
                return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                f"osascript -e 'delay {delay_sec}' -e 'tell app \"System Events\" to shut down'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("System shutdown failed: %s", exc)
    return False


def _system_cancel_shutdown() -> bool:
    try:
        if IS_WINDOWS:
            os.system("shutdown /a")
            return True
        if IS_LINUX and shutil.which("shutdown"):
            rc, _, _ = _run_shell("shutdown -c")
            return rc == 0
        if IS_MACOS:
            # AppleScript-scheduled shutdowns can't be reliably cancelled once
            # the delay block is sleeping; best effort only.
            return False
    except Exception as exc:
        log.debug("Cancel shutdown failed: %s", exc)
    return False


def _empty_trash() -> bool:
    try:
        if IS_WINDOWS:
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 1)  # type: ignore[attr-defined]
            return True
        if IS_LINUX:
            trash_dir = pathlib.Path.home() / ".local" / "share" / "Trash"
            if shutil.which("gio"):
                rc, _, _ = _run_shell("gio trash --empty")
                return rc == 0
            if trash_dir.exists():
                for sub in ("files", "info"):
                    p = trash_dir / sub
                    if p.exists():
                        for item in p.iterdir():
                            if item.is_dir():
                                shutil.rmtree(item, ignore_errors=True)
                            else:
                                item.unlink(missing_ok=True)
                return True
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"Finder\" to empty trash'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Empty trash failed: %s", exc)
    return False


def _open_settings_app() -> bool:
    try:
        if IS_WINDOWS:
            subprocess.Popen("start ms-settings:", shell=True)
            return True
        if IS_LINUX:
            for cmd in ("gnome-control-center", "systemsettings5", "unity-control-center"):
                if shutil.which(cmd):
                    subprocess.Popen([cmd])
                    return True
        if IS_MACOS:
            subprocess.Popen(["open", "x-apple.systempreferences:"])
            return True
    except Exception as exc:
        log.debug("Open settings failed: %s", exc)
    return False


def _close_active_window() -> bool:
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
            return True
        if IS_LINUX and _HAS_XDOTOOL:
            rc, _, _ = _run_shell("xdotool getactivewindow windowclose")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"w\" using {command down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Close window failed: %s", exc)
    return False


def _minimize_active_window() -> bool:
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
            return True
        if IS_LINUX and _HAS_XDOTOOL:
            rc, _, _ = _run_shell("xdotool getactivewindow windowminimize")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"m\" using {command down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Minimize window failed: %s", exc)
    # Generic keyboard fallback
    try:
        if IS_WINDOWS:
            pyautogui.hotkey("win", "down")
            return True
    except Exception:
        pass
    return False


def _maximize_active_window() -> bool:
    try:
        if IS_WINDOWS and _HAS_WIN32:
            hwnd = win32gui.GetForegroundWindow()
            win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
            return True
        if IS_LINUX and _HAS_WMCTRL:
            rc, _, _ = _run_shell("wmctrl -r :ACTIVE: -b add,maximized_vert,maximized_horz")
            return rc == 0
        if IS_MACOS:
            # No universal AppleScript maximize; double-click the green button
            # via System Events is app-dependent, so fall back to full screen.
            rc, _, _ = _run_shell(
                "osascript -e 'tell application \"System Events\" to keystroke "
                "\"f\" using {command down, control down}'"
            )
            return rc == 0
    except Exception as exc:
        log.debug("Maximize window failed: %s", exc)
    try:
        if IS_WINDOWS:
            pyautogui.hotkey("win", "up")
            return True
    except Exception:
        pass
    return False


def _show_desktop() -> bool:
    try:
        if IS_WINDOWS:
            pyautogui.hotkey("win", "d")
            return True
        if IS_LINUX and _HAS_WMCTRL:
            rc, _, _ = _run_shell("wmctrl -k on")
            return rc == 0
        if IS_MACOS:
            rc, _, _ = _run_shell("osascript -e 'tell application \"System Events\" to key code 103'")
            return rc == 0
    except Exception as exc:
        log.debug("Show desktop failed: %s", exc)
    return False


def _switch_window() -> bool:
    try:
        if IS_MACOS:
            pyautogui.hotkey("command", "tab")
        else:
            pyautogui.hotkey("alt", "tab")
        return True
    except Exception as exc:
        log.debug("Switch window failed: %s", exc)
        return False


def _open_application(name_or_exe: str) -> tuple[bool, str]:
    """
    Launch an application by best-effort name across platforms.
    Handles multi-word commands like "libreoffice --writer".
    Returns (success, message_detail).

    SECURITY: name_or_exe may be raw user-supplied text (a voice
    transcript or typed command that didn't match a known app in
    _APP_MAP). This function must never hand it to a shell — always use
    list-argument subprocess calls (the default shell=False) so that
    characters like `&&`, `;`, `|`, backticks etc. are treated as a
    literal (and almost certainly invalid) program name/arguments
    instead of being interpreted by a shell.
    """
    parts = name_or_exe.split()
    if not parts:
        return False, name_or_exe
    try:
        if IS_WINDOWS:
            exe = shutil.which(parts[0])
            if exe:
                subprocess.Popen([exe] + parts[1:])
                return True, name_or_exe
            # os.startfile resolves via the Windows "App Paths" / file
            # association registry — no shell involved.
            try:
                os.startfile(parts[0])  # type: ignore[attr-defined]
                return True, name_or_exe
            except OSError:
                return False, name_or_exe
        if IS_LINUX:
            # Split so "libreoffice --writer" becomes ["libreoffice", "--writer"]
            exe = shutil.which(parts[0]) or shutil.which(parts[0].lower())
            if exe:
                subprocess.Popen([exe] + parts[1:],
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return True, name_or_exe
            # gtk-launch: works for installed .desktop entries
            if shutil.which("gtk-launch"):
                rc = subprocess.run(
                    ["gtk-launch", parts[0]],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ).returncode
                if rc == 0:
                    return True, name_or_exe
            # snap run
            if shutil.which("snap"):
                rc = subprocess.run(
                    ["snap", "run", parts[0]],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                ).returncode
                if rc == 0:
                    return True, name_or_exe
            # flatpak run (search installed apps for partial name match)
            if shutil.which("flatpak"):
                listing = subprocess.run(
                    ["flatpak", "list", "--app", "--columns=application"],
                    capture_output=True, text=True,
                )
                if listing.returncode == 0:
                    for app_id in listing.stdout.splitlines():
                        if parts[0].lower() in app_id.lower():
                            subprocess.Popen(["flatpak", "run", app_id],
                                             stdout=subprocess.DEVNULL,
                                             stderr=subprocess.DEVNULL)
                            return True, app_id
            return False, name_or_exe
        if IS_MACOS:
            rc = subprocess.run(
                ["open", "-a", name_or_exe], capture_output=True,
            ).returncode
            return rc == 0, name_or_exe
    except Exception as exc:
        log.debug("Open application '%s' failed: %s", name_or_exe, exc)
    return False, name_or_exe


__all__ = [
    '_now_str',
    '_date_str',
    '_yes_no',
    '_bytes_to_human',
    '_duration_to_seconds', 'spoken_duration', 'friendly_error', 'parse_spoken_duration', 'strip_duration',
    '_open_url',
    '_run_shell',
    '_find_executable',
    '_internet_reachable',
    '_pyautogui_available',
    '_hotkey',
    '_press',
    '_take_screenshot',
    '_media_key',
    '_get_active_window_title',
    '_system_volume_set',
    '_system_volume_step',
    '_system_mute_toggle',
    '_open_path',
    '_lock_screen',
    '_system_sleep',
    '_system_restart',
    '_system_shutdown',
    '_system_cancel_shutdown',
    '_empty_trash',
    '_open_settings_app',
    '_close_active_window',
    '_minimize_active_window',
    '_maximize_active_window',
    '_show_desktop',
    '_switch_window',
    '_open_application',
]
