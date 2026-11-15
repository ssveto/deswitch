"""Read-only system detection: everything the planner needs before it asks for root."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from deswitch.core.desktop import Entry

SESSION_DIRS = (Path("/usr/share/wayland-sessions"), Path("/usr/share/xsessions"))
LAUNCHER_BINARIES = (
    "fuzzel",
    "wofi",
    "rofi",
    "anyrun",
    "walker",
    "tofi",
    "ulauncher",
    "hyprlauncher",
)
SNAPSHOT_BINARIES = ("snapper", "timeshift")
DISPLAY_MANAGER_UNIT = Path("/etc/systemd/system/display-manager.service")
OS_RELEASE = Path("/etc/os-release")
MOUNTS = Path("/proc/mounts")


@dataclass(frozen=True)
class System:
    os_id: str
    family: tuple[str, ...]
    display_manager: str | None
    sessions: dict[str, tuple[str, ...]]
    launchers: tuple[str, ...]
    root_fs: str | None
    snapshot_tools: tuple[str, ...]
    current_desktop: str

    @property
    def is_arch_family(self) -> bool:
        return "arch" in self.family

    def has_session(self, token: str) -> bool:
        return token in self.sessions


def detect() -> System:
    os_release = _os_release()
    os_id = os_release.get("ID", "")
    family = tuple(dict.fromkeys([os_id] + os_release.get("ID_LIKE", "").split()))
    return System(
        os_id=os_id,
        family=family,
        display_manager=_display_manager(),
        sessions=_sessions(),
        launchers=_present(LAUNCHER_BINARIES),
        root_fs=_root_fs(),
        snapshot_tools=_present(SNAPSHOT_BINARIES),
        current_desktop=os.environ.get("XDG_CURRENT_DESKTOP", ""),
    )


def _os_release() -> dict[str, str]:
    path = OS_RELEASE
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if "=" not in line or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _display_manager() -> str | None:
    if not DISPLAY_MANAGER_UNIT.exists():
        return None
    return DISPLAY_MANAGER_UNIT.resolve().name.removesuffix(".service")


def _sessions() -> dict[str, tuple[str, ...]]:
    """Map XDG_CURRENT_DESKTOP token (from DesktopNames) to session files."""
    found: dict[str, list[str]] = {}
    for directory in SESSION_DIRS:
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.desktop")):
            try:
                entry = Entry.read(path)
            except (OSError, UnicodeDecodeError):
                continue
            names = entry.get("DesktopNames") or ""
            tokens = [token.strip() for token in names.split(";") if token.strip()]
            if not tokens:
                continue
            for token in tokens:
                found.setdefault(token, []).append(str(path))
    return {token: tuple(paths) for token, paths in found.items()}


def _present(binaries: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(name for name in binaries if shutil.which(name))


def _root_fs() -> str | None:
    mounts = MOUNTS
    if not mounts.is_file():
        return None
    for line in mounts.read_text(encoding="utf-8").splitlines():
        fields = line.split()
        if len(fields) >= 3 and fields[1] == "/":
            return fields[2]
    return None
