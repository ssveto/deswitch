"""Package-manager interface.

Pacman and apt both implement this Protocol; the planner and helper never name
a specific backend, so adding a third one does not require touching the
pipeline.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class PackageManagerError(Exception):
    """The package manager could not be queried reliably."""


# Backends deswitch knows how to drive. A plan names one so the privileged
# helper never has to guess from /etc/os-release.
KNOWN_BACKENDS = ("arch", "apt")


@dataclass(frozen=True)
class Resolved:
    """Outcome of resolving package names without installing anything."""

    packages: tuple[str, ...] = ()
    download_bytes: int = 0
    unknown: tuple[str, ...] = ()
    error: str | None = None

    @property
    def count(self) -> int:
        return len(self.packages)


class PackageManager(Protocol):
    id: str
    binary: str

    def is_available(self) -> bool: ...

    def installed(self, packages: Sequence[str]) -> frozenset[str]: ...

    def owner(self, path: Path) -> str | None: ...

    def owners(self, paths: Sequence[Path]) -> Mapping[Path, str]: ...

    def resolve(self, packages: Sequence[str]) -> Resolved: ...

    def groups(self) -> Mapping[str, tuple[str, ...]]: ...

    def install_argv(self, packages: Sequence[str]) -> list[str]: ...

    def remove_argv(self, packages: Sequence[str]) -> list[str]: ...

    def orphans(self) -> tuple[str, ...]: ...


def human_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GiB"
