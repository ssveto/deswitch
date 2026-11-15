"""Compatibility probe.

``OnlyShowIn`` is only honoured by launchers that evaluate it against
``XDG_CURRENT_DESKTOP``, and that behaviour differs per desktop and per
launcher. Rather than guess, drop three throwaway entries into the user's
applications dir and ask a human which ones they can see.

Findings belong in ``docs/app-visibility.md``.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from deswitch.core.desktop import join_list, user_applications_dir
from deswitch.core.fs import atomic_write_text

PROBE_PREFIX = "deswitch-probe-"

# (filename, display name, OnlyShowIn token or None)
PROBE_ENTRIES: tuple[tuple[str, str, str | None], ...] = (
    ("deswitch-probe-always.desktop", "deswitch probe: visible everywhere", None),
    ("deswitch-probe-kde.desktop", "deswitch probe: KDE only", "KDE"),
    ("deswitch-probe-gnome.desktop", "deswitch probe: GNOME only", "GNOME"),
)

CHECKLIST: tuple[str, ...] = (
    "Plasma: app menu (Kickoff/Kicker)",
    "Plasma: KRunner search (press Super, type 'deswitch')",
    "Plasma: application dashboard",
    "GNOME: app grid ('Show Applications')",
    "GNOME: Super-key search",
    "Hyprland/niri: fuzzel (filtering is off by default; use --filter-desktop)",
    "Hyprland/niri: wofi or rofi drun (filtering is on by default)",
)


def render(name: str, only_show_in: str | None) -> str:
    lines = [
        "[Desktop Entry]",
        "Type=Application",
        f"Name={name}",
        "Comment=deswitch compatibility probe; safe to delete",
        "Exec=/bin/true",
        "Terminal=false",
        "Icon=applications-utilities",
        "Categories=Utility;",
    ]
    if only_show_in:
        lines.append(f"OnlyShowIn={join_list([only_show_in])}")
    return "\n".join(lines) + "\n"


def write(target: Path | None = None, *, refresh=None) -> list[Path]:
    directory = Path(target) if target else user_applications_dir()
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for filename, name, token in PROBE_ENTRIES:
        path = directory / filename
        atomic_write_text(path, render(name, token))
        written.append(path)
    (refresh or refresh_database)(directory)
    return written


def clean(target: Path | None = None, *, refresh=None) -> list[Path]:
    """Remove exactly the three probe entries, never another file with our prefix."""
    directory = Path(target) if target else user_applications_dir()
    if not directory.is_dir():
        return []
    removed: list[Path] = []
    for filename, _name, _token in PROBE_ENTRIES:
        path = directory / filename
        if path.is_file() or path.is_symlink():
            path.unlink()
            removed.append(path)
    if removed:
        (refresh or refresh_database)(directory)
    return removed


def refresh_database(directory: Path) -> bool:
    """Update the mimeinfo cache so launchers see changes immediately."""
    binary = shutil.which("update-desktop-database")
    if binary is None:
        return False
    try:
        result = subprocess.run(
            [binary, str(directory)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0
