"""Transaction journal: one log file per root operation, pruned to the last 20.

Every event and every line of tool output lands here, so a failed transaction can
be diagnosed without re-running it. The file is root-owned, mode 0640.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from deswitch.helper.events import Emitter


class Journal:
    def __init__(
        self,
        log_dir: Path,
        name: str,
        emit: Emitter,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self.log_dir = Path(log_dir)
        self.name = name
        self.emit = emit
        self.clock = clock or (lambda: datetime.now(UTC).isoformat(timespec="seconds"))
        self.path: Path | None = None
        self._handle: TextIO | None = None

    def __enter__(self) -> Journal:
        self.open()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def open(self) -> None:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            stamp = self.clock().replace(":", "-")
            path = self.log_dir / f"{stamp}-{self.name}.log"
            handle = open(path, "a", encoding="utf-8")  # noqa: SIM115 — closed in close()
            os.chmod(path, 0o640)
        except OSError:
            self.path = None
            self._handle = None
            return
        self.path = path
        self._handle = handle
        self._prune()

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def record(self, event: dict[str, object]) -> None:
        self.emit(event)
        if self._handle is not None:
            self._handle.write(json.dumps(event, sort_keys=True) + "\n")
            self._handle.flush()

    def trace(self, line: str) -> None:
        if self._handle is not None:
            self._handle.write(f"    {line}\n")
            self._handle.flush()

    def _prune(self, keep: int = 20) -> None:
        try:
            logs = sorted(self.log_dir.glob("*.log"))
        except OSError:
            return
        stale = logs[:-keep] if len(logs) > keep else []
        for path in stale:
            with contextlib.suppress(OSError):
                path.unlink()
