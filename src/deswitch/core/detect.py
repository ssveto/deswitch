"""Read-only system detection: everything the planner needs before it asks for root.

The session and display-manager probes are deliberately tolerant. A malformed
session file, an XDG-only session directory, a broken ``display-manager.service``
symlink or a session without ``DesktopNames`` must be *reported*, never crash
``deswitch detect`` or make a real session disappear from the report.
"""

from __future__ import annotations

import getpass
import os
import platform
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path

from deswitch.core.desktop import Entry
from deswitch.core.fs import xdg_config_home

SESSION_SUBDIRS = ("wayland-sessions", "xsessions")
DEFAULT_DATA_DIRS = (Path("/usr/local/share"), Path("/usr/share"))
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

# The agent binaries are often installed in /usr/lib rather than on PATH: the
# polkit-gnome and polkit-kde agents are started from an autostart entry, and
# hyprpolkitagent is a user service. Check both places, and the autostart
# entries last because they name the binary without implying it is present.
POLKIT_AGENT_BINARIES = (
    "polkit-gnome-authentication-agent-1",
    "polkit-kde-authentication-agent-1",
    "hyprpolkitagent",
    "lxpolkit",
)
POLKIT_AGENT_LIB_DIRS = (Path("/usr/lib"), Path("/usr/libexec"))
AUTOSTART_DIRS = (Path("/etc/xdg/autostart"),)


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
    display_manager_broken: bool = False
    polkit_agent: str | None = None
    unidentified_sessions: tuple[str, ...] = ()
    # Presentation only: the CLI's text output does not need these, but the
    # GUI header does, and a child process is the only way it learns them
    # without reading /etc itself.
    os_name: str = ""
    kernel: str = ""
    user: str = ""
    host: str = ""

    @property
    def is_arch_family(self) -> bool:
        return "arch" in self.family

    def has_session(self, token: str) -> bool:
        return token in self.sessions


def detect() -> System:
    os_release = _os_release()
    os_id = os_release.get("ID", "")
    family = tuple(dict.fromkeys([os_id] + os_release.get("ID_LIKE", "").split()))
    display_manager, broken = _display_manager()
    sessions, unidentified = _sessions()
    return System(
        os_id=os_id,
        family=family,
        display_manager=display_manager,
        display_manager_broken=broken,
        sessions=sessions,
        unidentified_sessions=unidentified,
        launchers=_present(LAUNCHER_BINARIES),
        root_fs=_root_fs(),
        snapshot_tools=_present(SNAPSHOT_BINARIES),
        current_desktop=_current_desktop(),
        polkit_agent=_polkit_agent(),
        os_name=_os_name(os_release, os_id),
        kernel=_kernel(),
        user=_user(),
        host=_host(),
    )


def _os_name(os_release: dict[str, str], os_id: str) -> str:
    for key in ("PRETTY_NAME", "NAME", "ID"):
        value = os_release.get(key, "").strip()
        if value:
            return value
    return os_id


def _kernel() -> str:
    try:
        return platform.release()
    except OSError:
        return ""


def _user() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return ""


def _host() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""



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


def session_dirs() -> tuple[Path, ...]:
    """Every directory that may contain session entries.

    ``$XDG_DATA_DIRS`` is honoured so a session installed under a custom
    prefix is found, plus the fixed system locations. Relative entries are
    invalid per the XDG spec and are ignored.
    """
    data_dirs: list[Path] = []
    for item in os.environ.get("XDG_DATA_DIRS", "").split(":"):
        candidate = Path(item) if item else None
        if candidate is not None and candidate.is_absolute():
            data_dirs.append(candidate)
    data_dirs.extend(DEFAULT_DATA_DIRS)

    ordered: list[Path] = []
    seen: set[Path] = set()
    for data_dir in data_dirs:
        for subdir in SESSION_SUBDIRS:
            directory = Path(os.path.abspath(os.fspath(data_dir / subdir)))
            if directory not in seen:
                seen.add(directory)
                ordered.append(directory)
    return tuple(ordered)


def _display_manager() -> tuple[str | None, bool]:
    """Return ``(unit name, broken)`` for the active display manager.

    Three cases matter and only one of them is an error:

    * absent — no unit at all, the profile decides whether one is installed;
    * a symlink that does not resolve — a leftover from a removed package; the
      name is still readable from the link, but the system cannot start it, so
      it must not be treated as a working manager;
    * a regular file — a unit copy rather than the usual alias; the name comes
      from ``ExecStart=``.
    """
    path = DISPLAY_MANAGER_UNIT
    if path.is_symlink():
        if not path.exists():
            target = os.readlink(path)
            name = Path(target).name.removesuffix(".service")
            return (name or None), True
        return path.resolve().name.removesuffix(".service"), False
    if path.is_file():
        return _unit_executable(path), False
    return None, False


def _unit_executable(path: Path) -> str | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        if not line.startswith("ExecStart="):
            continue
        command = line.split("=", 1)[1].strip().split()
        if command:
            return Path(command[0]).name
    return None


def _sessions() -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    """Map ``XDG_CURRENT_DESKTOP`` token to session files.

    A file without ``DesktopNames`` is still a real session. Fall back to the
    filename stem and keep the path in ``unidentified_sessions`` so the loss of
    metadata is visible instead of the session silently vanishing.
    """
    found: dict[str, list[str]] = {}
    unidentified: list[str] = []
    for directory in session_dirs():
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
                tokens = [path.stem]
                unidentified.append(str(path))
            for token in tokens:
                found.setdefault(token, []).append(str(path))
    return ({token: tuple(paths) for token, paths in found.items()}, tuple(unidentified))


def _polkit_agent() -> str | None:
    for name in POLKIT_AGENT_BINARIES:
        if shutil.which(name):
            return name
        for directory in POLKIT_AGENT_LIB_DIRS:
            if (directory / name).exists():
                return name

    for directory in (*AUTOSTART_DIRS, xdg_config_home() / "autostart"):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.desktop")):
            if "polkit" in path.name.lower():
                return path.stem
    return None


def _current_desktop() -> str:
    for variable in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
        value = os.environ.get(variable, "").strip()
        if value:
            return value
    return ""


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
