"""Desktop-entry sources, ownership, and the visibility decision.

Three separate jobs, kept in one module because they only make sense together:
find the entries that exist, work out which profile owns each one, and decide
whether the source allows deswitch to add an ``OnlyShowIn`` override.

Everything here is pure Python and read-only: the writer lives in
:mod:`deswitch.core.overrides`.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from deswitch.core.desktop import Entry, desktop_id
from deswitch.core.fs import xdg_data_home
from deswitch.core.profiles import Profile

DEFAULT_DATA_DIRS: tuple[Path, ...] = (Path("/usr/local/share"), Path("/usr/share"))
FLATPAK_SYSTEM_EXPORTS = Path("/var/lib/flatpak/exports/share")
FLATPAK_USER_EXPORTS = Path("flatpak") / "exports" / "share"

WRITE = "write"
SKIP = "skip"
CONFLICT = "conflict"

EntryReader = Callable[[Path], Entry]


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def xdg_data_dirs() -> tuple[Path, ...]:
    """Source data dirs, in XDG precedence order.

    ``$XDG_DATA_HOME`` is deliberately *not* a source: it is where our
    overrides are written. Only its Flatpak export subtree can contain entries
    deswitch did not write, and that is added when it exists.

    Relative entries are invalid per the XDG spec and are ignored. If that
    leaves nothing, the spec default applies.
    """
    value = os.environ.get("XDG_DATA_DIRS", "")
    raw_candidates = [Path(item) for item in value.split(":") if item]
    candidates = [_absolute(path) for path in raw_candidates if path.is_absolute()]
    if not value or not candidates:
        candidates = [_absolute(path) for path in DEFAULT_DATA_DIRS]

    ordered: list[Path] = []
    seen: set[Path] = set()
    for path in (*candidates, *_flatpak_dirs()):
        if path not in seen:
            seen.add(path)
            ordered.append(path)
    return tuple(ordered)


def _flatpak_dirs() -> tuple[Path, ...]:
    candidates = (FLATPAK_SYSTEM_EXPORTS, xdg_data_home() / FLATPAK_USER_EXPORTS)
    return tuple(path for path in candidates if path != xdg_data_home() and path.is_dir())


def build_index(data_dirs: Sequence[Path]) -> dict[str, Path]:
    """Map desktop-file ID to source path, first data dir wins.

    The XDG spec is explicit: a duplicate ID in a later data dir is ignored, not
    merged. Symlinked entries are indexed where the link lives; only broken
    links are dropped.
    """
    dirs = tuple(data_dirs)
    index: dict[str, Path] = {}
    for directory in dirs:
        applications = Path(directory) / "applications"
        if not applications.is_dir():
            continue
        for path in sorted(applications.rglob("*.desktop")):
            if not path.is_file():
                continue
            index.setdefault(desktop_id(path, dirs), path)
    return index


def find_source(desktop_id_value: str, index: Mapping[str, Path]) -> Path | None:
    return index.get(desktop_id_value)


# -- ownership -------------------------------------------------------------


def package_memberships(
    installed: Mapping[str, frozenset[str] | set[str] | tuple[str, ...]],
) -> dict[str, tuple[str, ...]]:
    """Invert ``profile -> packages`` into ``package -> profile ids``."""
    memberships: dict[str, list[str]] = {}
    for profile_id, packages in installed.items():
        for package in packages:
            memberships.setdefault(package, []).append(profile_id)
    return {package: tuple(ids) for package, ids in memberships.items()}


def ownership_map(
    index: Mapping[str, Path],
    profiles: Mapping[str, Profile],
    installed: Mapping[str, frozenset[str] | set[str] | tuple[str, ...]] | None,
    package_owners: Mapping[Path, str] | None = None,
    *,
    read_entry: EntryReader = Entry.read,
) -> dict[str, tuple[str, ...]]:
    """Decide which profiles own each indexed desktop entry.

    Priority: curated ``apps.owns`` first, then package ownership. Categories
    veto a package-owned entry that declares categories matching none of its
    owner's declared categories (a dependency pulled in a generic tool), and can
    otherwise widen an established ownership. They never create ownership on
    their own. ``installed`` maps profile id to the packages deswitch recorded
    for it (``added`` plus ``previously_present``). ``None`` means the root state
    is unreadable; the result then degrades to curated rules across every bundled
    profile, which is the only information left.
    """
    degraded = installed is None
    tokens: dict[str, set[str]] = {}
    curated: set[str] = set()

    for profile_id, profile in profiles.items():
        if not degraded and profile_id not in installed:
            continue
        for desktop_id_value in profile.apps.owns:
            if desktop_id_value in index:
                tokens.setdefault(desktop_id_value, set()).add(profile.desktop_token)
                curated.add(desktop_id_value)

    package_owned: set[str] = set()
    if not degraded and package_owners:
        memberships = package_memberships(installed)
        for desktop_id_value, path in index.items():
            if desktop_id_value in curated:
                continue
            package = package_owners.get(path) or package_owners.get(_absolute(path))
            if package is None:
                continue
            owners = {
                profile_id
                for profile_id in memberships.get(package, ())
                if profile_id in profiles
            }
            if not owners:
                continue

            # A package pulls its dependencies too, so ownership alone can tag a
            # generic tool (hwloc's lstopo, Qt utilities) with the desktop that
            # happened to install it. When the entry declares Categories and an
            # owner declares matching ones, require corroboration. An entry or a
            # profile without Categories has no evidence either way and is kept.
            try:
                categories = set(read_entry(index[desktop_id_value]).categories)
            except (OSError, UnicodeDecodeError):
                categories = set()
            kept = {
                profile_id
                for profile_id in owners
                if not categories
                or not profiles[profile_id].apps.categories
                or set(profiles[profile_id].apps.categories) & categories
            }
            if not kept:
                continue
            for profile_id in kept:
                tokens.setdefault(desktop_id_value, set()).add(
                    profiles[profile_id].desktop_token
                )
            package_owned.add(desktop_id_value)

        # Categories never make an entry owned on their own: plenty of entries
        # carry KDE/GNOME tags without belonging to either session, and some
        # carry both. They only widen an ownership that is already established.
        for desktop_id_value in sorted(package_owned):
            try:
                categories = set(read_entry(index[desktop_id_value]).categories)
            except (OSError, UnicodeDecodeError):
                continue
            if not categories:
                continue
            for profile_id in installed:
                profile = profiles.get(profile_id)
                if profile is None:
                    continue
                if set(profile.apps.categories) & categories:
                    tokens[desktop_id_value].add(profile.desktop_token)

    return {
        desktop_id_value: tuple(sorted(owners))
        for desktop_id_value, owners in tokens.items()
        if owners
    }


# -- visibility decision ---------------------------------------------------


@dataclass(frozen=True)
class Visibility:
    action: str  # write | skip | conflict
    tokens: tuple[str, ...] = ()
    reason: str = ""


def decide_visibility(entry: Entry, tokens: Sequence[str]) -> Visibility:
    """Decide whether the source may be overridden for ``tokens``.

    Packager intent always wins. deswitch only writes when the source has no
    visibility directive at all, which is what lets it avoid ever stripping a
    directive or emitting both in one file.
    """
    owners = tuple(sorted(dict.fromkeys(tokens)))
    if entry.is_hidden:
        return Visibility(SKIP, owners, "source is already Hidden/NoDisplay")
    if not owners:
        return Visibility(SKIP, (), "no profile owns this entry")

    only_count = entry.count("OnlyShowIn")
    not_count = entry.count("NotShowIn")
    if only_count > 1 or not_count > 1:
        return Visibility(SKIP, owners, "source duplicates a visibility directive")

    only = entry.only_show_in
    not_ = entry.not_show_in
    if only_count and not_count:
        return Visibility(SKIP, owners, "source has both OnlyShowIn and NotShowIn")

    if only_count:
        excluded = [token for token in owners if token not in only]
        if excluded:
            return Visibility(
                SKIP,
                owners,
                "packager OnlyShowIn excludes " + ", ".join(excluded) + "; left untouched",
            )
        return Visibility(SKIP, owners, "source already restricts to " + join_tokens(only))

    if not_count:
        excluded = [token for token in owners if token in not_]
        if excluded:
            return Visibility(
                SKIP,
                owners,
                "packager NotShowIn excludes " + ", ".join(excluded) + "; left untouched",
            )
        return Visibility(SKIP, owners, "source already excludes " + join_tokens(not_))

    return Visibility(WRITE, owners, "no packager visibility directive")


def join_tokens(tokens: Sequence[str]) -> str:
    return ";".join(tokens) + ";" if tokens else "(none)"
