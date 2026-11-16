"""Shared format validation for names that end up in argv or the filesystem.

The regexes used to live in :mod:`deswitch.core.plan`, which meant profile
loading could not validate itself without importing the planner. They are data
contracts, not planner details, so they live here and both sides import them.

Every function raises :class:`ValidationError` with a message naming the source
(profile file, state path, desktop ID). Failing at load time is the point: a typo
must never surface in the middle of a transaction or inside the root helper.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

PROFILE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
PACKAGE_RE = re.compile(r"^[A-Za-z0-9@._+][A-Za-z0-9@._+-]*$")
UNIT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$")
DESKTOP_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
DISPLAY_MANAGER_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class ValidationError(ValueError):
    """A bundled value does not match its documented format."""


def is_package(name: str) -> bool:
    return bool(PACKAGE_RE.fullmatch(name))


def validate_profile_fields(
    *,
    profile_id: str,
    name: str,
    desktop_token: str,
    session_files: Sequence[str],
    display_managers: Sequence[str],
    description: str = "",
    source: str = "<profile>",
) -> None:
    if not PROFILE_RE.fullmatch(profile_id):
        raise ValidationError(
            f"{source}: profile id {profile_id!r} must match {PROFILE_RE.pattern}"
        )
    if not name.strip():
        raise ValidationError(f"{source}: profile name must not be empty")
    if not DESKTOP_TOKEN_RE.fullmatch(desktop_token):
        raise ValidationError(
            f"{source}: desktop_token {desktop_token!r} must match {DESKTOP_TOKEN_RE.pattern}"
        )
    for path in session_files:
        if not Path(path).is_absolute() or not path.endswith(".desktop"):
            raise ValidationError(
                f"{source}: session file {path!r} must be an absolute *.desktop path"
            )
    for manager in display_managers:
        if not DISPLAY_MANAGER_RE.fullmatch(manager):
            raise ValidationError(
                f"{source}: display manager {manager!r} must match {DISPLAY_MANAGER_RE.pattern}"
            )
    if description:
        if len(description) > 160:
            raise ValidationError(f"{source}: description must be at most 160 characters")
        if any(character in description for character in ("\n", "\r", "\0")):
            raise ValidationError(f"{source}: description must be a single line")


def validate_apps(
    owns: Sequence[str],
    defaults: Mapping[str, str],
    *,
    source: str = "<profile>",
) -> None:
    seen: set[str] = set()
    for desktop_id in owns:
        if "/" in desktop_id or "\\" in desktop_id or not desktop_id.endswith(".desktop"):
            raise ValidationError(
                f"{source}: apps.owns entry {desktop_id!r} must be a flat *.desktop file ID"
            )
        if desktop_id in seen:
            raise ValidationError(f"{source}: apps.owns lists {desktop_id!r} twice")
        seen.add(desktop_id)

    for mime_type, desktop_id in defaults.items():
        if "/" not in mime_type:
            raise ValidationError(
                f"{source}: apps.defaults key {mime_type!r} must be a MIME type like 'text/plain'"
            )
        if not desktop_id.endswith(".desktop"):
            raise ValidationError(
                f"{source}: apps.defaults[{mime_type!r}] must name a *.desktop entry"
            )
        if any(character in f"{mime_type}{desktop_id}" for character in ("\n", "\r", "\0")):
            raise ValidationError(
                f"{source}: apps.defaults[{mime_type!r}] contains a newline or NUL"
            )


def validate_packages(
    packages: Mapping[str, Sequence[str]],
    *,
    source: str = "<profile>",
) -> None:
    """Validate package names and the cumulative-tier invariant.

    Tiers are cumulative (``core ⊂ recommended ⊂ full``), so a package repeated
    in two tiers would be installed twice in the plan and make the state's
    ``added`` list ambiguous.
    """
    first_tier: dict[str, str] = {}
    for tier, names in packages.items():
        seen: set[str] = set()
        for name in names:
            if not PACKAGE_RE.fullmatch(name):
                raise ValidationError(f"{source}: packages.{tier} has invalid name {name!r}")
            if name in seen:
                raise ValidationError(f"{source}: packages.{tier} lists {name!r} twice")
            seen.add(name)
            if name in first_tier:
                raise ValidationError(
                    f"{source}: {name!r} appears in both packages.{first_tier[name]} "
                    f"and packages.{tier}; tiers are cumulative"
                )
            first_tier[name] = tier
