"""Root-side state: which packages deswitch added, so removal is exact.

``/var/lib/deswitch/state.json`` is world-readable on purpose (it holds package
names, nothing sensitive) so the unprivileged CLI can answer ``deswitch status``
and short-circuit a no-op install without a password prompt.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from deswitch.core.profiles import TIERS
from deswitch.core.validation import PROFILE_RE, UNIT_NAME_RE, is_package

STATE_DIR = Path("/var/lib/deswitch")
STATE_PATH = STATE_DIR / "state.json"
LOG_DIR = Path("/var/log/deswitch")
STATE_VERSION = 1
STATUSES = ("in_progress", "complete", "incomplete", "removed")


class StateError(Exception):
    """The state file exists but cannot be trusted."""


@dataclass
class ProfileState:
    tier: str
    status: str
    added: tuple[str, ...] = ()
    previously_present: tuple[str, ...] = ()
    installed_at: str | None = None
    snapshot: str | None = None
    log: str | None = None
    display_manager: str | None = None

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise StateError(f"unknown status {self.status!r}")
        if self.tier not in TIERS:
            raise StateError(f"unknown tier {self.tier!r}; expected one of {', '.join(TIERS)}")
        for name in (*self.added, *self.previously_present):
            if not is_package(name):
                raise StateError(f"invalid package name {name!r}")
        if self.display_manager is not None and not UNIT_NAME_RE.match(self.display_manager):
            raise StateError(f"invalid display manager unit {self.display_manager!r}")

    def to_json(self) -> dict[str, object]:
        return {
            "tier": self.tier,
            "status": self.status,
            "added": list(self.added),
            "previously_present": list(self.previously_present),
            "installed_at": self.installed_at,
            "snapshot": self.snapshot,
            "log": self.log,
            "display_manager": self.display_manager,
        }

    @classmethod
    def from_json(cls, raw: object) -> ProfileState:
        if not isinstance(raw, Mapping):
            raise StateError("profile entry must be an object")
        added = raw.get("added", [])
        if not isinstance(added, list) or not all(isinstance(item, str) for item in added):
            raise StateError("profile entry 'added' must be a list of strings")
        previous = raw.get("previously_present", [])
        if not isinstance(previous, list) or not all(isinstance(item, str) for item in previous):
            raise StateError("profile entry 'previously_present' must be a list of strings")
        tier = raw.get("tier")
        if not isinstance(tier, str) or not tier:
            raise StateError("profile entry 'tier' must be a string")
        return cls(
            tier=tier,
            status=str(raw.get("status", "")),
            added=tuple(added),
            previously_present=tuple(previous),
            installed_at=_optional_str(raw.get("installed_at")),
            snapshot=_optional_str(raw.get("snapshot")),
            log=_optional_str(raw.get("log")),
            display_manager=_optional_str(raw.get("display_manager")),
        )


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


@dataclass
class State:
    profiles: dict[str, ProfileState] = field(default_factory=dict)
    history: list[dict[str, object]] = field(default_factory=list)
    path: Path = STATE_PATH

    @classmethod
    def read(cls, path: Path | None = None) -> State:
        target = Path(path) if path else STATE_PATH
        if not target.exists():
            return cls(path=target)
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise StateError(f"{target}: {exc}") from exc
        if not isinstance(raw, Mapping):
            raise StateError(f"{target}: top level must be an object")
        version = raw.get("version")
        if version != STATE_VERSION:
            raise StateError(f"{target}: unsupported state version {version!r}")
        profiles_raw = raw.get("profiles") or {}
        if not isinstance(profiles_raw, Mapping):
            raise StateError(f"{target}: 'profiles' must be an object")
        history = raw.get("history") or []
        if not isinstance(history, list):
            raise StateError(f"{target}: 'history' must a list")
        profiles: dict[str, ProfileState] = {}
        for name, value in profiles_raw.items():
            key = str(name)
            if not PROFILE_RE.fullmatch(key):
                raise StateError(f"{target}: invalid profile key {key!r}")
            try:
                profiles[key] = ProfileState.from_json(value)
            except StateError as exc:
                raise StateError(f"{target}: profile {key!r}: {exc}") from exc
        return cls(
            profiles=profiles,
            history=[entry for entry in history if isinstance(entry, dict)],
            path=target,
        )

    def to_json(self) -> dict[str, object]:
        return {
            "version": STATE_VERSION,
            "profiles": {name: entry.to_json() for name, entry in self.profiles.items()},
            "history": self.history,
        }

    def write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(self.to_json(), indent=2, sort_keys=True) + "\n"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.path)
        _fsync_dir(self.path.parent)

    def get(self, profile_id: str) -> ProfileState | None:
        return self.profiles.get(profile_id)

    def put(self, profile_id: str, entry: ProfileState) -> None:
        self.profiles[profile_id] = entry


def removal_candidates(state: State, profile_id: str) -> tuple[str, ...]:
    """Packages recorded for ``profile_id`` that no other active profile needs.

    A package is protected when another profile added it or found it already
    present during its own install. ``previously_present`` is never consulted for
    the profile being removed: those packages existed before deswitch touched the
    system, so they are never ours to remove.
    """
    entry = state.get(profile_id)
    if entry is None:
        raise StateError(f"profile {profile_id!r} is not recorded in {state.path}")
    shared: set[str] = set()
    for other_id, other in state.profiles.items():
        if other_id != profile_id and other.status != "removed":
            shared.update(other.added)
            # A package that was already present when another profile was
            # installed is still part of that profile's environment. Removing it
            # for this profile would break the other one (the display manager is
            # the obvious example: KDE adds sddm, then GNOME installs while sddm
            # is already present and records it as previously_present).
            shared.update(other.previously_present)
    return tuple(package for package in entry.added if package not in shared)


def shared_packages(state: State, profile_id: str) -> tuple[str, ...]:
    """Packages of ``profile_id`` that another profile also owns (kept on removal)."""
    entry = state.get(profile_id)
    if entry is None:
        return ()
    candidates = set(removal_candidates(state, profile_id))
    return tuple(package for package in entry.added if package not in candidates)


def _fsync_dir(directory: Path) -> None:
    try:
        fd = os.open(directory, os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
