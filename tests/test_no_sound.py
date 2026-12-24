"""Text mode must work on a computer with no usable sound system at all (a
server, a container, a broken driver).
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_text_mode_without_any_sound_system(tmp_path):
    # What `import sounddevice` does when PortAudio can't initialise
    (tmp_path / "sounddevice.py").write_text(
        "raise RuntimeError('Error initializing PortAudio')")
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    env.update(HOME=str(home), USERPROFILE=str(home),
               PYTHONPATH=os.pathsep.join([str(tmp_path), str(ROOT)]),
               SDL_AUDIODRIVER="no-such-driver", SDL_VIDEODRIVER="dummy",
               PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, "-m", "jarvis", "--text"], cwd=tmp_path,
                       input="set a timer for ten minutes\n", capture_output=True,
                       encoding="utf-8", env=env, timeout=60)
    assert "Timer #1 set for 10 minutes." in p.stdout, p.stdout[-2000:] + p.stderr[-2000:]
    assert p.returncode == 0, p.stderr[-2000:]
    assert "sound" in p.stdout.lower(), "say why there is no voice"
