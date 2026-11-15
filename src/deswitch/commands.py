"""Locate the entrypoints the GUI and the CLI shell out to.

Privileged work always goes through ``pkexec deswitch-helper``; everything else
runs the unprivileged CLI. A packaged install has both console scripts on
``PATH``; a development checkout falls back to the current interpreter's module
form so an editable install works without ``PATH`` surgery.
"""

from __future__ import annotations

import shutil
import sys


def cli_argv(*args: str) -> list[str]:
    packaged = shutil.which("deswitch")
    if packaged:
        return [packaged, *args]
    return [sys.executable, "-m", "deswitch", *args]


def helper_argv(verb: str, *extra: str) -> list[str]:
    packaged = shutil.which("deswitch-helper")
    if packaged:
        return ["pkexec", packaged, verb, *extra]
    return ["pkexec", sys.executable, "-m", "deswitch.helper", verb, *extra]


def pkexec_available() -> bool:
    return shutil.which("pkexec") is not None
