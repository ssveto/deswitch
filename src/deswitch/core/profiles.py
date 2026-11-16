"""Desktop-environment profiles: which packages, which app entries, which defaults.

Profiles are data (bundled TOML), never code. Package names are *seeds* and are
grouped by backend (``[packages.arch]``, ``[packages.apt]``): the planner
resolves them against the running system's package manager before anything is
installed, so a stale name surfaces as an error in the dry-run rather than in
the middle of a transaction. A profile without a list for the active backend
fails before root is asked for.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from importlib import resources

from deswitch.core.validation import (
    PROFILE_RE,
    ValidationError,
    validate_apps,
    validate_packages,
    validate_profile_fields,
)

TIERS = ("core", "recommended", "full")
DEFAULT_TIER = "recommended"


class ProfileError(Exception):
    """A bundled profile is missing or malformed."""


@dataclass(frozen=True)
class AppRules:
    owns: tuple[str, ...] = ()
    categories: tuple[str, ...] = ()
    defaults: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    desktop_token: str
    session_files: tuple[str, ...]
    display_managers: tuple[str, ...]
    packages: Mapping[str, Mapping[str, tuple[str, ...]]]
    description: str = ""
    apps: AppRules = field(default_factory=AppRules)

    @property
    def backends(self) -> tuple[str, ...]:
        """Package-manager backends this profile has package names for."""
        return tuple(sorted(self.packages))

    def packages_for(self, tier: str, backend: str = "arch") -> tuple[str, ...]:
        """Tiers are cumulative: core ⊂ recommended ⊂ full, per backend."""
        if tier not in TIERS:
            raise ValueError(f"unknown tier {tier!r}; expected one of {', '.join(TIERS)}")
        tiers = self.packages.get(backend)
        if tiers is None:
            raise ProfileError(
                f"profile {self.id!r} has no package list for backend {backend!r} "
                f"(known: {', '.join(self.backends)})"
            )
        selected: list[str] = []
        for name in TIERS[: TIERS.index(tier) + 1]:
            selected.extend(tiers.get(name, ()))
        return tuple(dict.fromkeys(selected))

    def all_packages(self, backend: str = "arch") -> tuple[str, ...]:
        return self.packages_for("full", backend)


def _as_tuple(value: object, source: str, key: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ProfileError(f"{source}: {key} must be a list of strings")
    return tuple(value)


def parse(raw: Mapping[str, object], source: str = "<memory>") -> Profile:
    profile_raw = raw.get("profile")
    if not isinstance(profile_raw, Mapping):
        raise ProfileError(f"{source}: missing [profile] table")

    def required(key: str) -> str:
        value = profile_raw.get(key)
        if not isinstance(value, str) or not value:
            raise ProfileError(f"{source}: [profile] {key} must be a non-empty string")
        return value

    packages_raw = raw.get("packages") or {}
    if not isinstance(packages_raw, Mapping):
        raise ProfileError(f"{source}: [packages] must be a table")
    if not packages_raw:
        raise ProfileError(f"{source}: missing [packages.<backend>] table")

    packages: dict[str, dict[str, tuple[str, ...]]] = {}
    for backend, raw_tiers in packages_raw.items():
        if not isinstance(backend, str) or not PROFILE_RE.fullmatch(backend):
            raise ProfileError(
                f"{source}: package backend {backend!r} must match {PROFILE_RE.pattern}"
            )
        if not isinstance(raw_tiers, Mapping):
            raise ProfileError(f"{source}: packages.{backend} must be a table")
        tiers: dict[str, tuple[str, ...]] = {}
        for tier in TIERS:
            names = _as_tuple(raw_tiers.get(tier), source, f"packages.{backend}.{tier}")
            if not names:
                raise ProfileError(f"{source}: packages.{backend}.{tier} must not be empty")
            tiers[tier] = names
        try:
            validate_packages(tiers, source=f"{source} [packages.{backend}]")
        except ValidationError as exc:
            raise ProfileError(str(exc)) from exc
        packages[backend] = tiers

    apps_raw = raw.get("apps") or {}
    if not isinstance(apps_raw, Mapping):
        raise ProfileError(f"{source}: [apps] must be a table")
    defaults_raw = apps_raw.get("defaults") or {}
    if not isinstance(defaults_raw, Mapping):
        raise ProfileError(f"{source}: [apps.defaults] must be a table")

    profile_id = required("id")
    profile_name = required("name")
    desktop_token = required("desktop_token")
    description = profile_raw.get("description", "")
    if not isinstance(description, str):
        raise ProfileError(f"{source}: [profile] description must be a string")
    session_files = _as_tuple(
        profile_raw.get("session_files"), source, "profile.session_files"
    )
    display_managers = _as_tuple(
        profile_raw.get("display_managers"), source, "profile.display_managers"
    )
    owns = _as_tuple(apps_raw.get("owns"), source, "apps.owns")
    defaults = {str(key): str(value) for key, value in defaults_raw.items()}
    try:
        validate_profile_fields(
            profile_id=profile_id,
            name=profile_name,
            desktop_token=desktop_token,
            session_files=session_files,
            display_managers=display_managers,
            description=description,
            source=source,
        )
        validate_apps(owns, defaults, source=source)
    except ValidationError as exc:
        raise ProfileError(str(exc)) from exc

    return Profile(
        id=profile_id,
        name=profile_name,
        desktop_token=desktop_token,
        session_files=session_files,
        display_managers=display_managers,
        packages=packages,
        description=description,
        apps=AppRules(
            owns=owns,
            categories=_as_tuple(apps_raw.get("categories"), source, "apps.categories"),
            defaults=defaults,
        ),
    )


def _parse_text(name: str, text: str) -> Profile:
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ProfileError(f"{name}: {exc}") from exc
    return parse(raw, name)


def load_all() -> dict[str, Profile]:
    profiles: dict[str, Profile] = {}
    root = resources.files("deswitch.profiles")
    for name in sorted(entry.name for entry in root.iterdir() if entry.name.endswith(".toml")):
        try:
            text = root.joinpath(name).read_text(encoding="utf-8")
        except OSError as exc:
            raise ProfileError(f"{name}: {exc}") from exc
        profile = _parse_text(name, text)
        if profile.id in profiles:
            raise ProfileError(f"{name}: duplicate profile id {profile.id!r}")
        profiles[profile.id] = profile
    if not profiles:
        raise ProfileError("no profiles bundled")
    return profiles


def load(profile_id: str) -> Profile:
    profiles = load_all()
    try:
        return profiles[profile_id]
    except KeyError:
        known = ", ".join(sorted(profiles))
        raise ProfileError(f"unknown profile {profile_id!r}; known: {known}") from None
