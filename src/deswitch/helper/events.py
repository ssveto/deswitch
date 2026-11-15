"""Newline-delimited JSON events on stdout. One object per line, nothing else.

The GUI parses these; the CLI renders them; the log file stores them verbatim.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import TextIO

Emitter = Callable[[dict[str, object]], None]


def make_emitter(stream: TextIO | None = None) -> Emitter:
    target = stream if stream is not None else sys.stdout

    def emit(event: dict[str, object]) -> None:
        target.write(json.dumps(event, sort_keys=True) + "\n")
        target.flush()

    return emit


def null_emitter(_event: dict[str, object]) -> None:
    return None
