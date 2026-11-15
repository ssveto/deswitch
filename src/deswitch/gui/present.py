"""Presentation helpers for the GUI.

Everything here takes the JSON artifacts the CLI prints (``plan --json``,
``status --json``, ``remove --json``, ``apps sync --json``) and returns plain
rows and strings. No Qt, no subprocess: the widgets stay thin and this module is
tested without a display.

All input is treated as untrusted: these documents cross a process boundary and
may come from an older or newer deswitch.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from deswitch.core.events import Progress
from deswitch.core.pkg import human_bytes

Row = tuple[str, str]


def _text(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _int(value: object, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return ()
    return tuple(value)


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _join(items: Sequence[str], limit: int = 10) -> str:
    shown = ", ".join(items[:limit])
    if len(items) > limit:
        shown += ", ..."
    return shown


# -- plan ------------------------------------------------------------------


def plan_is_noop(plan: Mapping[str, object]) -> bool:
    """Mirror ``Plan.is_noop``: nothing to install and no DM to enable."""
    manager = _mapping(plan.get("display_manager"))
    return not _strings(plan.get("packages")) and manager.get("enable") is None


def snapshot_requested(plan: Mapping[str, object]) -> bool:
    return bool(_mapping(plan.get("snapshot")).get("requested"))


def plan_rows(plan: Mapping[str, object], *, session: bool | None = None) -> list[Row]:
    profile = _text(plan.get("profile"), "?")
    tier = _text(plan.get("tier"), "?")
    packages = _strings(plan.get("packages"))
    present = _strings(plan.get("previously_present"))
    download = _int(plan.get("download_bytes"))

    summary = f"{len(packages)} to install, {human_bytes(download)} download"
    if present:
        summary += f"; {len(present)} already present"

    rows: list[Row] = [
        ("Profile", f"{profile} (tier {tier})"),
        ("Packages", summary),
    ]
    if session is not None:
        rows.append(("Session", "present" if session else "not present yet"))
    rows.append(("Snapshot", _snapshot(plan)))
    rows.append(("Display manager", _display_manager(plan)))

    excluded = _strings(plan.get("excluded"))
    if excluded:
        rows.append(("Excluded", _join(excluded)))
    for warning in _strings(plan.get("warnings")):
        rows.append(("Warning", warning))
    return rows


def _snapshot(plan: Mapping[str, object]) -> str:
    snapshot = _mapping(plan.get("snapshot"))
    if not snapshot.get("requested"):
        return "unavailable (no snapshot tool detected)"
    tool = _text(snapshot.get("tool"), "snapshot")
    config = _text(snapshot.get("config"))
    if config:
        return f"{tool} (config {config}), automatic"
    return f"{tool}, automatic"


def _display_manager(plan: Mapping[str, object]) -> str:
    manager = _mapping(plan.get("display_manager"))
    existing = _text(manager.get("existing"))
    enable = _text(manager.get("enable"))
    action = _text(manager.get("action"))
    reason = _text(manager.get("reason"))

    if existing:
        text = f"{existing} (kept, never changed)"
    elif action == "install" and enable:
        text = f"none found; would install and enable {enable}"
    elif action == "enable" and enable:
        text = f"none found; would enable installed {enable}"
    else:
        text = "none found; no display manager would be enabled"
    if reason:
        text += f" - {reason}"
    return text


# -- removal ---------------------------------------------------------------


def removal_rows(preview: Mapping[str, object]) -> list[Row]:
    profile = _text(preview.get("profile"), "?")
    tier = _text(preview.get("tier"), "?")
    status = _text(preview.get("status"), "?")
    packages = _strings(preview.get("packages"))
    shared = _strings(preview.get("shared"))
    orphans = _strings(preview.get("orphans"))

    rows: list[Row] = [
        ("Profile", f"{profile} (tier {tier}, status {status})"),
        (
            "Would remove",
            f"{len(packages)} packages" if packages else "nothing (state only)",
        ),
    ]
    if shared:
        rows.append(("Kept", f"{len(shared)} shared with another profile: {_join(shared)}"))
    if orphans:
        rows.append(
            ("Orphans", f"{len(orphans)} (pacman -s removes them too): {_join(orphans)}")
        )
    return rows


def removal_payload(preview: Mapping[str, object]) -> dict[str, object]:
    """The minimal request ``deswitch-helper remove`` validates against state."""
    return {
        "plan_version": 1,
        "profile": _text(preview.get("profile")),
        "packages": list(_strings(preview.get("packages"))),
    }


# -- status ----------------------------------------------------------------


def status_rows(status: Mapping[str, object]) -> list[Mapping[str, object]]:
    rows = status.get("profiles")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def installed_profiles(status: Mapping[str, object]) -> list[Mapping[str, object]]:
    return [row for row in status_rows(status) if row.get("installed") is True]


def session_of(status: Mapping[str, object], profile_id: str) -> bool | None:
    for row in status_rows(status):
        if row.get("id") == profile_id:
            value = row.get("session")
            return value if isinstance(value, bool) else None
    return None


def profile_label(row: Mapping[str, object]) -> str:
    name = _text(row.get("name"), _text(row.get("id"), "?"))
    profile_id = _text(row.get("id"), "?")
    label = f"{name} ({profile_id})"
    if row.get("installed") is True:
        label += " - installed"
    return label


# -- app visibility --------------------------------------------------------


def apps_rows(report: Mapping[str, object]) -> list[Row]:
    counts = _mapping(report.get("counts"))
    rows: list[Row] = [
        ("Written", str(_int(counts.get("write")))),
        ("Removed", str(_int(counts.get("remove")))),
        ("Skipped", str(_int(counts.get("skip")))),
        ("Conflicts", str(_int(counts.get("conflict")))),
    ]
    if report.get("dry_run") is True:
        rows.append(("Mode", "dry run (nothing was changed)"))
    refresh = _mapping(report.get("refresh"))
    if refresh.get("missing") is True:
        rows.append(("Database", "update-desktop-database not found; re-login to refresh"))
    elif refresh.get("ok") is True:
        rows.append(("Database", "updated"))
    return rows


def change_lines(report: Mapping[str, object]) -> list[str]:
    changes = report.get("changes")
    if not isinstance(changes, list):
        return []
    lines: list[str] = []
    for change in changes:
        if not isinstance(change, Mapping):
            continue
        line = (
            f"{_text(change.get('action'), '?'):<8} "
            f"{_text(change.get('kind'), '?'):<8} "
            f"{_text(change.get('name'), '?')}"
        )
        reason = _text(change.get("reason"))
        if reason:
            line += f"  {reason}"
        lines.append(line)
    return lines


# -- progress --------------------------------------------------------------


def describe_progress(progress: Progress) -> str:
    """One line for the progress label; the widgets stay free of this logic."""
    if progress.errors:
        return "Failed: " + progress.errors[-1]
    if progress.done:
        if progress.exit_code not in (None, 0):
            return f"Finished with exit code {progress.exit_code}"
        return "Finished"
    if progress.phase == "install" or progress.phase == "remove":
        if progress.total:
            where = f" {progress.package}" if progress.package else ""
            return f"{progress.phase.capitalize()} {progress.current}/{progress.total}{where}"
        return progress.phase.capitalize()
    if progress.phase:
        detail = f" ({progress.phase_state})" if progress.phase_state else ""
        return f"{progress.phase.replace('_', ' ').capitalize()}{detail}"
    return "Starting..."
