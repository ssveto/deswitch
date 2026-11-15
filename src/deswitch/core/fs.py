"""Small filesystem helpers shared by the unprivileged core.

Everything here is deliberately boring: XDG path validation and an atomic text
write. Both are easy to get subtly wrong and both are used by the app-visibility
code that writes into the user's home.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


def xdg_data_home() -> Path:
    """Return a usable ``$XDG_DATA_HOME``.

    The XDG Base Directory spec says relative values are invalid and must be
    ignored. Honouring one would write into the current working directory.
    """
    value = os.environ.get("XDG_DATA_HOME", "")
    if value:
        candidate = Path(value)
        if candidate.is_absolute():
            return candidate
    return Path.home() / ".local" / "share"


def xdg_config_home() -> Path:
    """Return a usable ``$XDG_CONFIG_HOME`` with the same absolute-path rule."""
    value = os.environ.get("XDG_CONFIG_HOME", "")
    if value:
        candidate = Path(value)
        if candidate.is_absolute():
            return candidate
    return Path.home() / ".config"


def xdg_state_home() -> Path:
    """Return a usable ``$XDG_STATE_HOME`` with the same absolute-path rule."""
    value = os.environ.get("XDG_STATE_HOME", "")
    if value:
        candidate = Path(value)
        if candidate.is_absolute():
            return candidate
    return Path.home() / ".local" / "state"


def atomic_write_text(path: Path, text: str, *, mode: int = 0o644) -> Path:
    """Write ``text`` to ``path`` atomically, replacing a symlink rather than following it.

    A desktop entry override must never be observable half-written: the user copy
    shadows the system entry, so a truncated file hides the application entirely.
    ``os.replace`` also means an attacker-controlled symlink at the destination is
    replaced, not written through.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target
