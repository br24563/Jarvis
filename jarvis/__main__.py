"""Allows ``python -m jarvis`` as an alternative to the console-script
entry point installed by setup.
"""
from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    main()
