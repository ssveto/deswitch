"""One transaction at a time.

Two pacman instances will happily corrupt each other's view of the database, so
the helper takes an exclusive lock on ``/run/deswitch.lock`` before doing
anything. Non-blocking: a second invocation fails immediately with a clear error
instead of hanging behind a 3 GB download.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path

LOCK_PATH = Path("/run/deswitch.lock")


class Locked(Exception):
    """Another deswitch transaction is already running."""


class FileLock:
    def __init__(self, path: Path = LOCK_PATH) -> None:
        self.path = Path(path)
        self._fd: int | None = None

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            raise Locked(str(self.path)) from exc
        self._fd = fd

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None

    def __enter__(self) -> FileLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()
