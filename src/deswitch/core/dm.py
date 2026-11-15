"""Display-manager policy.

The DM is deliberately not part of a profile's package seeds. Profiles only
declare which managers their session is known to work with; this module decides
what to keep, enable or install, and which DM packages to remove from the
expanded transaction.

Rules:

* an active DM is always kept and never replaced;
* if no DM is active but one is installed, enable that one;
* if none is installed, install SDDM only when the profile offers a graphical
  login (KDE/GNOME) or another DM is already present;
* a compositor profile with no DM and none installed is left at a TTY, with a
  warning rather than an unwanted Xorg dependency.
"""

from __future__ import annotations

from dataclasses import dataclass

from deswitch.core.detect import System
from deswitch.core.pkg.base import PackageManager
from deswitch.core.profiles import Profile

DEFAULT_DM = "sddm"


@dataclass(frozen=True)
class DmSpec:
    id: str
    unit: str
    binary: str
    packages: tuple[str, ...]
    companions: tuple[str, ...] = ()
    auto_install: bool = False


REGISTRY: dict[str, DmSpec] = {
    "sddm": DmSpec(
        id="sddm",
        unit="sddm.service",
        binary="sddm",
        packages=("sddm",),
        companions=("sddm-kcm",),
        auto_install=True,
    ),
    "gdm": DmSpec(id="gdm", unit="gdm.service", binary="gdm", packages=("gdm",)),
    "lightdm": DmSpec(
        id="lightdm",
        unit="lightdm.service",
        binary="lightdm",
        packages=("lightdm", "lightdm-gtk-greeter"),
    ),
    "lxdm": DmSpec(id="lxdm", unit="lxdm.service", binary="lxdm", packages=("lxdm",)),
    "ly": DmSpec(id="ly", unit="ly.service", binary="ly", packages=("ly",)),
    "slim": DmSpec(id="slim", unit="slim.service", binary="slim", packages=("slim",)),
}


@dataclass(frozen=True)
class DmDecision:
    active: str | None
    chosen: str | None
    action: str  # keep | enable | install | none
    install: tuple[str, ...] = ()
    enable: str | None = None
    exclude: frozenset[str] = frozenset()
    reason: str = ""


def known_packages(spec: DmSpec) -> frozenset[str]:
    return frozenset((*spec.packages, *spec.companions))


def all_known_packages() -> frozenset[str]:
    packages: set[str] = set()
    for spec in REGISTRY.values():
        packages.update(known_packages(spec))
    return frozenset(packages)


def excluded_for(chosen: str | None) -> frozenset[str]:
    """Every known DM package except the one we are keeping/installing."""
    if chosen is None:
        return all_known_packages()
    packages: set[str] = set()
    for dm_id, spec in REGISTRY.items():
        if dm_id != chosen:
            packages.update(known_packages(spec))
    return frozenset(packages)


def installed_managers(package_manager: PackageManager) -> frozenset[str]:
    primary = {spec.id: spec.packages[0] for spec in REGISTRY.values()}
    installed = package_manager.installed(tuple(sorted(primary.values())))
    return frozenset(dm_id for dm_id, package in primary.items() if package in installed)


def decide(
    profile: Profile,
    system: System,
    package_manager: PackageManager,
    *,
    request: str = "auto",
) -> DmDecision:
    """Return the DM action for this profile without touching the system."""
    if request not in ("auto", "none"):
        raise ValueError(f"unknown display-manager request {request!r}")

    active = system.display_manager
    if active:
        chosen = active if active in REGISTRY else None
        reason = "" if chosen else f"{active} is not managed by deswitch"
        return DmDecision(
            active=active,
            chosen=chosen,
            action="keep",
            exclude=excluded_for(chosen),
            reason=reason,
        )

    if request == "none":
        return DmDecision(
            active=None,
            chosen=None,
            action="none",
            exclude=excluded_for(None),
            reason="display-manager management disabled",
        )

    installed = installed_managers(package_manager)
    if installed:
        preferred = [*profile.display_managers, DEFAULT_DM, *sorted(installed)]
        chosen = next(
            (dm_id for dm_id in preferred if dm_id in installed and dm_id in REGISTRY),
            None,
        )
        if chosen is not None:
            return DmDecision(
                active=None,
                chosen=chosen,
                action="enable",
                enable=chosen,
                exclude=excluded_for(chosen),
            )

    # No active DM and nothing installed. Only pull a DM when the profile is a
    # full desktop; a compositor user may deliberately want a TTY.
    if profile.display_managers:
        for dm_id in (*profile.display_managers, DEFAULT_DM):
            spec = REGISTRY.get(dm_id)
            if spec is None or not spec.auto_install:
                continue
            return DmDecision(
                active=None,
                chosen=dm_id,
                action="install",
                install=spec.packages,
                enable=dm_id,
                exclude=excluded_for(dm_id),
                reason="no display manager found",
            )

    return DmDecision(
        active=None,
        chosen=None,
        action="none",
        exclude=excluded_for(None),
        reason="no display manager found; start the session from a TTY",
    )
