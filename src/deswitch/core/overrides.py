"""User-side app visibility: ``OnlyShowIn`` overrides, manifest, MIME defaults.

Two kinds of file are written, both owned by the user:

* ``$XDG_DATA_HOME/applications/<id>`` — a byte-preserving copy of a system
  desktop entry with one ``OnlyShowIn`` line added. It shadows the system entry
  because ``$XDG_DATA_HOME`` precedes ``$XDG_DATA_DIRS``.
* ``$XDG_CONFIG_HOME/<token>-mimeapps.list`` — default applications for one
  session. Never ``mimeapps.list`` itself; that file belongs to the user.

``$XDG_STATE_HOME/deswitch/overrides.json`` records both, so the next sync can
detect a changed source and ``apps undo`` can remove exactly what was written.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from deswitch.core import apps, probe
from deswitch.core.desktop import Entry, join_list
from deswitch.core.fs import (
    atomic_write_text,
    xdg_config_home,
    xdg_data_home,
    xdg_state_home,
)
from deswitch.core.profiles import Profile

MANIFEST_VERSION = 1
MANIFEST_NAME = "overrides.json"

WRITE = apps.WRITE
REMOVE = "remove"
SKIP = apps.SKIP
CONFLICT = apps.CONFLICT
UNCHANGED = "unchanged"

OVERRIDE = "override"
MIME = "mime"

Refresh = Callable[[Path], bool]


class OverrideError(Exception):
    """The manifest or a user file cannot be handled safely."""


# -- report ----------------------------------------------------------------


@dataclass(frozen=True)
class Change:
    kind: str  # override | mime
    name: str
    action: str  # write | remove | skip | conflict
    reason: str = ""


@dataclass(frozen=True)
class SyncReport:
    changes: tuple[Change, ...] = ()
    dry_run: bool = False
    refreshed: bool = False
    refresh_missing: bool = False

    def count(self, action: str) -> int:
        return sum(1 for change in self.changes if change.action == action)

    @property
    def has_conflicts(self) -> bool:
        return self.count(CONFLICT) > 0

    def to_json(self) -> dict[str, object]:
        return {
            "version": 1,
            "dry_run": self.dry_run,
            "counts": {
                action: self.count(action) for action in (WRITE, REMOVE, SKIP, CONFLICT)
            },
            "changes": [
                {
                    "kind": change.kind,
                    "name": change.name,
                    "action": change.action,
                    "reason": change.reason,
                }
                for change in self.changes
            ],
            "refresh": {"ok": self.refreshed, "missing": self.refresh_missing},
        }


# -- manifest --------------------------------------------------------------


@dataclass(frozen=True)
class OverrideRecord:
    source: str
    source_sha256: str
    target: str
    target_sha256: str
    tokens: tuple[str, ...]
    written_at: str

    def to_json(self) -> dict[str, object]:
        return {
            "source": self.source,
            "source_sha256": self.source_sha256,
            "target": self.target,
            "target_sha256": self.target_sha256,
            "tokens": list(self.tokens),
            "written_at": self.written_at,
        }

    @classmethod
    def from_json(cls, raw: object, name: str) -> OverrideRecord:
        values = _record(
            raw,
            ("source", "source_sha256", "target", "target_sha256", "written_at"),
            name,
        )
        tokens = raw.get("tokens")
        if not isinstance(tokens, list) or not all(isinstance(item, str) for item in tokens):
            raise OverrideError(f"manifest entry {name!r}: tokens must be a list of strings")
        return cls(tokens=tuple(tokens), **values)


@dataclass(frozen=True)
class MimeRecord:
    path: str
    sha256: str
    profile: str
    written_at: str

    def to_json(self) -> dict[str, object]:
        return {
            "path": self.path,
            "sha256": self.sha256,
            "profile": self.profile,
            "written_at": self.written_at,
        }

    @classmethod
    def from_json(cls, raw: object, name: str) -> MimeRecord:
        values = _record(raw, ("path", "sha256", "profile", "written_at"), name)
        return cls(**values)


def _section(raw: Mapping[str, object], key: str, target: Path) -> Mapping[str, object]:
    value = raw.get(key)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise OverrideError(f"{target}: {key!r} must be an object")
    return value


def _record(raw: object, keys: tuple[str, ...], name: str) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise OverrideError(f"manifest entry {name!r} must be an object")
    values: dict[str, str] = {}
    for key in keys:
        value = raw.get(key)
        if not isinstance(value, str) or not value:
            raise OverrideError(f"manifest entry {name!r}: {key} must be a non-empty string")
        values[key] = value
    return values


@dataclass
class Manifest:
    path: Path
    overrides: dict[str, OverrideRecord] = field(default_factory=dict)
    mimeapps: dict[str, MimeRecord] = field(default_factory=dict)

    @classmethod
    def default_path(cls) -> Path:
        return xdg_state_home() / "deswitch" / MANIFEST_NAME

    @classmethod
    def read(cls, path: Path | None = None) -> Manifest:
        target = Path(path) if path else cls.default_path()
        if not target.is_symlink() and not target.exists():
            return cls(path=target)
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise OverrideError(f"{target}: {exc}") from exc
        if not isinstance(raw, Mapping):
            raise OverrideError(f"{target}: top level must be an object")
        version = raw.get("version")
        if version != MANIFEST_VERSION:
            raise OverrideError(f"{target}: unsupported manifest version {version!r}")
        overrides_raw = _section(raw, "overrides", target)
        mime_raw = _section(raw, "mimeapps", target)
        try:
            overrides = {
                str(name): OverrideRecord.from_json(value, str(name))
                for name, value in overrides_raw.items()
            }
            mimeapps = {
                str(name): MimeRecord.from_json(value, str(name))
                for name, value in mime_raw.items()
            }
        except OverrideError as exc:
            raise OverrideError(f"{target}: {exc}") from exc
        return cls(path=target, overrides=overrides, mimeapps=mimeapps)

    def to_json(self) -> dict[str, object]:
        return {
            "version": MANIFEST_VERSION,
            "overrides": {name: record.to_json() for name, record in self.overrides.items()},
            "mimeapps": {name: record.to_json() for name, record in self.mimeapps.items()},
        }

    def write(self) -> None:
        payload = json.dumps(self.to_json(), indent=2, sort_keys=True) + "\n"
        try:
            atomic_write_text(self.path, payload)
        except OSError as exc:
            raise OverrideError(f"{self.path}: {exc}") from exc


# -- sync ------------------------------------------------------------------


def default_applications_dir() -> Path:
    return xdg_data_home() / "applications"


def default_refresh(directory: Path) -> bool:
    return probe.refresh_database(directory)


def sync(
    *,
    index: Mapping[str, Path],
    ownership: Mapping[str, tuple[str, ...]],
    profiles: Mapping[str, Profile],
    installed: Iterable[str] | None,
    manifest: Manifest,
    applications_dir: Path | None = None,
    config_home: Path | None = None,
    dry_run: bool = False,
    now: datetime | None = None,
    refresh: Refresh | None = None,
) -> SyncReport:
    apps_dir = Path(applications_dir) if applications_dir else default_applications_dir()
    config_dir = Path(config_home) if config_home else xdg_config_home()
    stamp = _stamp(now)

    override_changes, overrides = sync_overrides(
        index,
        ownership,
        manifest=manifest,
        applications_dir=apps_dir,
        dry_run=dry_run,
        stamp=stamp,
    )
    mime_changes, mimeapps = sync_mime(
        profiles,
        installed=installed,
        manifest=manifest,
        config_home=config_dir,
        dry_run=dry_run,
        stamp=stamp,
    )

    if not dry_run and (
        overrides != manifest.overrides or mimeapps != manifest.mimeapps
    ):
        Manifest(manifest.path, overrides, mimeapps).write()

    changes = tuple(override_changes + mime_changes)
    refreshed = False
    refresh_missing = False
    if not dry_run and any(change.action in (WRITE, REMOVE) for change in override_changes):
        if refresh is None:
            refresh_missing = shutil.which("update-desktop-database") is None
            refreshed = False if refresh_missing else default_refresh(apps_dir)
        else:
            refreshed = bool(refresh(apps_dir))
    return SyncReport(
        changes=changes,
        dry_run=dry_run,
        refreshed=refreshed,
        refresh_missing=refresh_missing,
    )


def sync_overrides(
    index: Mapping[str, Path],
    ownership: Mapping[str, tuple[str, ...]],
    *,
    manifest: Manifest,
    applications_dir: Path,
    dry_run: bool = False,
    stamp: str | None = None,
) -> tuple[list[Change], dict[str, OverrideRecord]]:
    stamp = stamp or _stamp(None)
    records: dict[str, OverrideRecord] = {}
    changes: list[Change] = []

    for name in sorted(set(ownership) | set(manifest.overrides)):
        record = manifest.overrides.get(name)
        source = index.get(name)
        if not _safe_desktop_id(name):
            changes.append(Change(OVERRIDE, name, CONFLICT, "unsafe desktop file ID"))
            if record is not None:
                records[name] = record
            continue

        target = Path(applications_dir) / name
        if source is None:
            if record is None:
                continue
            change, keep = _remove_managed(
                OVERRIDE,
                name,
                record,
                target,
                "source entry disappeared",
                dry_run=dry_run,
            )
            changes.append(change)
            if keep:
                records[name] = record
            continue

        try:
            raw = Path(source).read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            changes.append(
                Change(OVERRIDE, name, SKIP, f"cannot read source {source}: {exc}")
            )
            if record is not None:
                records[name] = record
            continue

        entry = Entry.from_text(text)
        tokens = ownership.get(name, ())
        decision = apps.decide_visibility(entry, tokens)

        if decision.action != WRITE:
            if record is None:
                changes.append(
                    Change(
                        OVERRIDE,
                        name,
                        decision.action,
                        f"{decision.reason} ({source})",
                    )
                )
                continue
            change, keep = _remove_managed(
                OVERRIDE,
                name,
                record,
                target,
                f"{decision.reason}; removed stale override ({source})",
                dry_run=dry_run,
            )
            changes.append(change)
            if keep:
                records[name] = record
            continue

        content = entry.set("OnlyShowIn", join_list(decision.tokens)).text()
        source_hash = hashlib.sha256(raw).hexdigest()
        target_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()

        if record is None and _exists(target):
            changes.append(
                Change(
                    OVERRIDE,
                    name,
                    CONFLICT,
                    f"target exists and is not managed by deswitch: {target} ({source})",
                )
            )
            continue
        if (
            record is not None
            and _exists(target)
            and _file_sha256(target) != record.target_sha256
        ):
            changes.append(
                Change(
                    OVERRIDE,
                    name,
                    CONFLICT,
                    f"target was modified after deswitch wrote it: {target}; "
                    f"run 'deswitch apps undo --force' ({source})",
                )
            )
            records[name] = record
            continue

        unchanged = (
            record is not None
            and record.source_sha256 == source_hash
            and record.target_sha256 == target_hash
            and record.tokens == decision.tokens
            and _read_text(target) == content
        )
        new_record = OverrideRecord(
            source=str(source),
            source_sha256=source_hash,
            target=str(target),
            target_sha256=target_hash,
            tokens=decision.tokens,
            written_at=stamp,
        )
        if unchanged:
            records[name] = record
            continue

        if not dry_run:
            atomic_write_text(target, content)
        records[name] = new_record
        changes.append(
            Change(
                OVERRIDE,
                name,
                WRITE,
                f"OnlyShowIn={join_list(decision.tokens)} from {source}",
            )
        )

    return changes, records


def sync_mime(
    profiles: Mapping[str, Profile],
    *,
    installed: Iterable[str] | None,
    manifest: Manifest,
    config_home: Path,
    dry_run: bool = False,
    stamp: str | None = None,
) -> tuple[list[Change], dict[str, MimeRecord]]:
    stamp = stamp or _stamp(None)
    active = set(installed or ())
    desired: dict[str, Profile] = {}
    for profile_id in sorted(active):
        profile = profiles.get(profile_id)
        if profile is None or not profile.apps.defaults:
            continue
        name = mime_filename(profile)
        if not _safe_mime_name(name):
            continue
        if name in desired:
            continue
        desired[name] = profile

    records: dict[str, MimeRecord] = {}
    changes: list[Change] = []

    for name in sorted(set(desired) | set(manifest.mimeapps)):
        record = manifest.mimeapps.get(name)
        profile = desired.get(name)
        target = Path(config_home) / name

        if profile is None:
            if record is None:
                continue
            change, keep = _remove_mime(
                name,
                record,
                target,
                "profile is no longer installed",
                dry_run=dry_run,
            )
            changes.append(change)
            if keep:
                records[name] = record
            continue

        try:
            content = render_mime(profile.apps.defaults)
        except OverrideError as exc:
            changes.append(Change(MIME, name, CONFLICT, str(exc)))
            if record is not None:
                records[name] = record
            continue
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()

        if record is None and _exists(target):
            changes.append(
                Change(
                    MIME,
                    name,
                    CONFLICT,
                    f"target exists and is not managed by deswitch: {target}",
                )
            )
            continue
        if record is not None and _exists(target) and _file_sha256(target) != record.sha256:
            changes.append(
                Change(
                    MIME,
                    name,
                    CONFLICT,
                    f"target was modified after deswitch wrote it: {target}; "
                    "run 'deswitch apps undo --force'",
                )
            )
            records[name] = record
            continue

        if (
            record is not None
            and record.sha256 == content_hash
            and record.profile == profile.id
            and _read_text(target) == content
        ):
            records[name] = record
            continue

        if not dry_run:
            atomic_write_text(target, content)
        records[name] = MimeRecord(
            path=str(target),
            sha256=content_hash,
            profile=profile.id,
            written_at=stamp,
        )
        changes.append(Change(MIME, name, WRITE, f"defaults for {profile.desktop_token}"))

    return changes, records


def render_mime(defaults: Mapping[str, str]) -> str:
    lines = ["[Default Applications]"]
    for key in sorted(defaults):
        value = defaults[key]
        if any(character in f"{key}{value}" for character in ("\n", "\r", "\0")):
            raise OverrideError(f"invalid newline or NUL in default for {key!r}")
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def mime_filename(profile: Profile) -> str:
    return f"{profile.desktop_token.lower()}-mimeapps.list"


# -- undo ------------------------------------------------------------------


@dataclass(frozen=True)
class UndoReport:
    changes: tuple[Change, ...] = ()
    refreshed: bool = False
    refresh_missing: bool = False

    def count(self, action: str) -> int:
        return sum(1 for change in self.changes if change.action == action)

    @property
    def has_conflicts(self) -> bool:
        return self.count(CONFLICT) > 0

    def to_json(self) -> dict[str, object]:
        return {
            "version": 1,
            "counts": {
                action: self.count(action) for action in (REMOVE, SKIP, CONFLICT)
            },
            "changes": [
                {
                    "kind": change.kind,
                    "name": change.name,
                    "action": change.action,
                    "reason": change.reason,
                }
                for change in self.changes
            ],
            "refresh": {"ok": self.refreshed, "missing": self.refresh_missing},
        }


def undo(
    *,
    manifest: Manifest,
    applications_dir: Path | None = None,
    config_home: Path | None = None,
    force: bool = False,
    refresh: Refresh | None = None,
) -> UndoReport:
    apps_dir = Path(applications_dir) if applications_dir else default_applications_dir()
    config_dir = Path(config_home) if config_home else xdg_config_home()
    changes: list[Change] = []
    overrides: dict[str, OverrideRecord] = {}
    mimeapps: dict[str, MimeRecord] = {}

    for name, record in sorted(manifest.overrides.items()):
        if not _safe_desktop_id(name):
            changes.append(Change(OVERRIDE, name, CONFLICT, "unsafe desktop file ID"))
            overrides[name] = record
            continue
        change, keep = _remove_managed(
            OVERRIDE,
            name,
            record,
            Path(record.target),
            "removed override",
            dry_run=False,
            force=force,
            expected_parent=apps_dir,
        )
        changes.append(change)
        if keep:
            overrides[name] = record

    for name, record in sorted(manifest.mimeapps.items()):
        if not _safe_mime_name(name):
            changes.append(Change(MIME, name, CONFLICT, "unsafe MIME file name"))
            mimeapps[name] = record
            continue
        change, keep = _remove_mime(
            name,
            record,
            Path(record.path),
            "removed defaults file",
            dry_run=False,
            force=force,
            expected_parent=config_dir,
        )
        changes.append(change)
        if keep:
            mimeapps[name] = record

    if overrides != manifest.overrides or mimeapps != manifest.mimeapps:
        Manifest(manifest.path, overrides, mimeapps).write()

    refreshed = False
    refresh_missing = False
    if any(change.action == REMOVE for change in changes):
        if refresh is None:
            refresh_missing = shutil.which("update-desktop-database") is None
            refreshed = False if refresh_missing else default_refresh(apps_dir)
        else:
            refreshed = bool(refresh(apps_dir))
    return UndoReport(tuple(changes), refreshed, refresh_missing)


# -- internals -------------------------------------------------------------


def _remove_managed(
    kind: str,
    name: str,
    record: OverrideRecord,
    target: Path,
    reason: str,
    *,
    dry_run: bool,
    force: bool = False,
    expected_parent: Path | None = None,
) -> tuple[Change, bool]:
    if expected_parent is not None and not _direct_child(target, expected_parent):
        return (
            Change(kind, name, CONFLICT, f"target is outside {expected_parent}: {target}"),
            True,
        )
    if not _exists(target):
        return Change(kind, name, REMOVE, f"{reason} (target already absent)"), False
    if _file_sha256(target) != record.target_sha256 and not force:
        return (
            Change(
                kind,
                name,
                CONFLICT,
                f"target was modified after deswitch wrote it: {target}; "
                "pass --force to remove it",
            ),
            True,
        )
    if not dry_run:
        target.unlink()
    return Change(kind, name, REMOVE, reason), False


def _remove_mime(
    name: str,
    record: MimeRecord,
    target: Path,
    reason: str,
    *,
    dry_run: bool,
    force: bool = False,
    expected_parent: Path | None = None,
) -> tuple[Change, bool]:
    if expected_parent is not None and not _direct_child(target, expected_parent):
        return (
            Change(MIME, name, CONFLICT, f"target is outside {expected_parent}: {target}"),
            True,
        )
    if not _exists(target):
        return Change(MIME, name, REMOVE, f"{reason} (target already absent)"), False
    if _file_sha256(target) != record.sha256 and not force:
        return (
            Change(
                MIME,
                name,
                CONFLICT,
                f"target was modified after deswitch wrote it: {target}; "
                "pass --force to remove it",
            ),
            True,
        )
    if not dry_run:
        target.unlink()
    return Change(MIME, name, REMOVE, reason), False


def _safe_name(name: str) -> bool:
    return bool(name) and name not in (".", "..") and not any(
        character in name for character in ("/", "\\", "\0")
    )


def _safe_desktop_id(name: str) -> bool:
    return _safe_name(name) and name.endswith(".desktop")


def _safe_mime_name(name: str) -> bool:
    # mimeapps.list itself belongs to the user; only per-desktop files are ours.
    return _safe_name(name) and name.endswith("-mimeapps.list") and name != "mimeapps.list"


def _direct_child(path: Path, directory: Path) -> bool:
    return Path(os.path.abspath(os.fspath(path))).parent == Path(
        os.path.abspath(os.fspath(directory))
    )


def _exists(path: Path) -> bool:
    return path.is_symlink() or path.exists()


def _file_sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _read_text(path: Path) -> str | None:
    try:
        return Path(path).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _stamp(now: datetime | None) -> str:
    moment = now or datetime.now(UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
