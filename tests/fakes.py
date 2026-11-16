from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

from deswitch.core.pkg.base import Resolved


class FakeRunner:
    """Records pacman argv/kwargs and replays canned CompletedProcess results."""

    def __init__(
        self,
        responses: Sequence[tuple[int, str, str]] | None = None,
        *,
        stdout: str = "",
        stderr: str = "",
        returncode: int = 0,
    ) -> None:
        self.responses = list(responses or [(returncode, stdout, stderr)])
        self.calls: list[list[str]] = []
        self.kwargs: list[dict[str, object]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        self.kwargs.append(kwargs)
        index = 0 if len(self.responses) == 1 else min(len(self.calls) - 1, len(self.responses) - 1)
        returncode, stdout, stderr = self.responses[index]
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)


class FakePacman:
    """Duck-typed stand-in for Pacman; no subprocess, no system access."""

    id = "arch"
    binary = "pacman"

    def __init__(
        self,
        installed: Sequence[str] = (),
        resolved: Sequence[str] = ("hyprland", "fuzzel"),
        download_bytes: int = 1024,
        unknown: Sequence[str] = (),
        orphans: Sequence[str] = (),
        available: bool = True,
        groups: dict[str, Sequence[str]] | None = None,
        owners: dict[Path, str] | None = None,
    ) -> None:
        self._installed = set(installed)
        self._resolved = tuple(resolved)
        self._download_bytes = download_bytes
        self._unknown = tuple(unknown)
        self._orphans = tuple(orphans)
        self._available = available
        self._groups = {name: tuple(members) for name, members in (groups or {}).items()}
        self._owners = dict(owners or {})
        self.resolve_calls: list[tuple[str, ...]] = []

    def is_available(self) -> bool:
        return self._available

    def installed(self, packages: Sequence[str]) -> frozenset[str]:
        return frozenset(name for name in packages if name in self._installed)

    def owner(self, path) -> str | None:
        return self.owners([Path(path)]).get(Path(path))

    def owners(self, paths: Sequence[Path]) -> dict[Path, str]:
        return {
            Path(path): self._owners[Path(path)]
            for path in paths
            if Path(path) in self._owners
        }

    def resolve(self, packages: Sequence[str]) -> Resolved:
        self.resolve_calls.append(tuple(packages))
        if self._unknown:
            return Resolved(unknown=self._unknown)
        # Mirror `pacman -Sp --needed`: never re-resolve what is already installed.
        resolved = tuple(name for name in self._resolved if name not in self._installed)
        return Resolved(packages=resolved, download_bytes=self._download_bytes)

    def groups(self) -> dict[str, tuple[str, ...]]:
        return self._groups

    def install_argv(self, packages: Sequence[str]) -> list[str]:
        return [
            "pacman",
            "-S",
            "--needed",
            "--noconfirm",
            "--noprogressbar",
            "--color=never",
            "--",
            *packages,
        ]

    def remove_argv(self, packages: Sequence[str]) -> list[str]:
        return [
            "pacman",
            "-Rns",
            "--noconfirm",
            "--noprogressbar",
            "--color=never",
            "--",
            *packages,
        ]

    def orphans(self) -> tuple[str, ...]:
        return self._orphans
