"""Package-manager backends.

The planner, the CLI and the root helper talk to the :class:`PackageManager`
Protocol, so the pipeline never names pacman or apt directly. A backend is
chosen once, from ``/etc/os-release``, and its id travels in the plan JSON so
the helper picks the same one.

Arch is the mature implementation; apt is new, and profiles only list the
backends they have real package names for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from deswitch.core.pkg.apt import Apt
from deswitch.core.pkg.arch import Pacman
from deswitch.core.pkg.base import (
    KNOWN_BACKENDS,
    PackageManager,
    PackageManagerError,
    Resolved,
    human_bytes,
)

if TYPE_CHECKING:
    from deswitch.core.detect import System

REGISTRY: dict[str, type[PackageManager]] = {
    "arch": Pacman,
    "apt": Apt,
}

# Families in /etc/os-release that select a backend directly. Everything else
# falls back to whichever manager is actually on PATH.
FAMILY_BACKENDS = {
    "arch": "arch",
    "debian": "apt",
    "ubuntu": "apt",
}


def manager_by_id(backend: str) -> PackageManager:
    try:
        return REGISTRY[backend]()
    except KeyError:
        raise PackageManagerError(
            f"unknown package-manager backend {backend!r}; "
            f"known: {', '.join(KNOWN_BACKENDS)}"
        ) from None


def for_system(system: System) -> PackageManager:
    """Choose the backend for a detected system, or explain why none fits."""
    for family in system.family:
        backend = FAMILY_BACKENDS.get(family)
        if backend is not None:
            return REGISTRY[backend]()
    for backend in KNOWN_BACKENDS:
        candidate = REGISTRY[backend]()
        if candidate.is_available():
            return candidate
    name = system.os_id or "this system"
    raise PackageManagerError(
        f"no supported package manager for {name}; deswitch drives pacman and apt"
    )


__all__ = [
    "Apt",
    "KNOWN_BACKENDS",
    "PackageManager",
    "PackageManagerError",
    "Pacman",
    "Resolved",
    "for_system",
    "human_bytes",
    "manager_by_id",
]
