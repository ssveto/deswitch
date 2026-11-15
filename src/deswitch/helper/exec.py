"""Subprocess execution with line streaming.

Injectable so tests can assert the exact argv without running pacman. Output is
merged (stderr into stdout) because pacman writes progress and errors to both and
ordering matters when you are reading a log after a failure.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Sequence
from typing import Protocol

LineHandler = Callable[[str], None]


class ExecError(Exception):
    """The command could not be started at all."""


class Executor(Protocol):
    def run(self, argv: Sequence[str], on_line: LineHandler | None = None) -> int: ...


class SubprocessExecutor:
    def run(self, argv: Sequence[str], on_line: LineHandler | None = None) -> int:
        try:
            process = subprocess.Popen(
                list(argv),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env={**os.environ, "LC_ALL": "C", "LANG": "C"},
            )
        except OSError as exc:
            raise ExecError(f"{argv[0]}: {exc}") from exc
        assert process.stdout is not None
        try:
            for line in process.stdout:
                if on_line is not None:
                    on_line(line.rstrip("\n"))
        finally:
            process.stdout.close()
        return process.wait()


class RecordingExecutor:
    """Test double: records argv, replays canned output, returns a canned code."""

    def __init__(
        self,
        output: Sequence[str] = (),
        returncode: int = 0,
    ) -> None:
        self.output = list(output)
        self.returncode = returncode
        self.calls: list[list[str]] = []

    def run(self, argv: Sequence[str], on_line: LineHandler | None = None) -> int:
        self.calls.append(list(argv))
        if on_line is not None:
            for line in self.output:
                on_line(line)
        return self.returncode
