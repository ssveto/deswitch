"""apt backend (Debian, Ubuntu and derivatives).

The protocol is the same one pacman implements: read-only queries here, and
``install_argv`` / ``remove_argv`` only *build* the command line the root helper
runs. All parsing happens under ``LC_ALL=C`` because apt and dpkg are localised.

apt has no equivalent of ``pacman -Sg``: Debian expresses desktop stacks as
metapackages, and a metapackage is resolved like any other name, so ``groups()``
is empty by design.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from deswitch.core.pkg.base import PackageManagerError, Resolved

Runner = Callable[..., subprocess.CompletedProcess]
Which = Callable[[str], str | None]

UNABLE_RE = re.compile(r"Unable to locate package\s+(\S+)")
NEED_RE = re.compile(r"Need to get\s+([\d,.]+)\s*([kMG]?B)\s+of archives")
URI_RE = re.compile(r"^'[^']+'\s+\S+\s+(\d+)(?:\s|$)")
UNIT_BYTES = {"B": 1, "kB": 1000, "MB": 1000**2, "GB": 1000**3}

# `dpkg -S` accepts many paths per call; chunk so one failure stays cheap.
OWNERS_CHUNK = 256

# apt-get never prompts for a package name (all names are validated against
# PACKAGE_RE), so `--` is unnecessary, but the dpkg options are not: the helper
# runs with stdin on /dev/null and a conffile prompt would fail the transaction.
DPKG_OPTIONS = (
    "-o",
    "Dpkg::Options::=--force-confdef",
    "-o",
    "Dpkg::Options::=--force-confold",
    "-o",
    "Dpkg::Use-Pty=0",
)


class Apt:
    id = "apt"
    binary = "apt-get"

    def __init__(self, runner: Runner | None = None, which: Which | None = None) -> None:
        self._run: Runner = runner or subprocess.run
        self._which: Which = which or shutil.which

    def _call(
        self, args: Sequence[str], *, binary: str | None = None
    ) -> subprocess.CompletedProcess:
        argv = [binary or self.binary, *args]
        try:
            return self._run(
                argv,
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
                stdin=subprocess.DEVNULL,
                env={
                    **os.environ,
                    "LC_ALL": "C",
                    "LANG": "C",
                    "DEBIAN_FRONTEND": "noninteractive",
                },
            )
        except subprocess.TimeoutExpired as exc:
            raise PackageManagerError(f"{argv[0]} timed out") from exc
        except OSError as exc:
            raise PackageManagerError(f"{argv[0]}: {exc}") from exc

    def is_available(self) -> bool:
        return self._which(self.binary) is not None

    def installed(self, packages: Sequence[str]) -> frozenset[str]:
        """Which of *packages* dpkg reports as fully installed.

        ``dpkg-query -W`` also prints packages that are known but only in the
        ``rc`` (config-files) or ``un`` (unknown) state, so the status column is
        what decides. An unknown name is a normal answer and exits 1.
        """
        names = list(packages)
        if not names:
            return frozenset()
        result = self._call(
            ["--show", "--showformat=${binary:Package} ${db:Status-Abbrev}\n", *names],
            binary="dpkg-query",
        )
        if result.returncode not in (0, 1):
            detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
            raise PackageManagerError(f"dpkg-query failed: {detail}")
        found: set[str] = set()
        for line in result.stdout.splitlines():
            fields = line.split(None, 1)
            if len(fields) != 2:
                continue
            name, status = fields[0], fields[1].strip()
            if status.startswith("ii"):
                found.add(_unqualified(name))
        return frozenset(name for name in names if _unqualified(name) in found)

    def owner(self, path: Path) -> str | None:
        absolute = _absolute(path)
        return self.owners([absolute]).get(absolute)

    def owners(self, paths: Sequence[Path]) -> Mapping[Path, str]:
        unique: dict[Path, None] = {}
        for path in paths:
            unique.setdefault(_absolute(path), None)
        if not unique:
            return {}

        owned: dict[Path, str] = {}
        for chunk in _chunks(list(unique), OWNERS_CHUNK):
            result = self._call(["-S", *(str(path) for path in chunk)], binary="dpkg")
            if result.returncode not in (0, 1):
                detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
                raise PackageManagerError(f"dpkg -S failed: {detail}")
            owned.update(_parse_owners(result.stdout))
        return owned

    def groups(self) -> Mapping[str, tuple[str, ...]]:
        return {}

    def _resolve_once(
        self, names: Sequence[str]
    ) -> tuple[subprocess.CompletedProcess, tuple[str, ...], int]:
        result = self._call(["--simulate", "--no-install-recommends", "install", *names])
        packages: list[str] = []
        for line in result.stdout.splitlines():
            if line.startswith("Inst "):
                fields = line.split()
                if len(fields) >= 2:
                    packages.append(fields[1])
        resolved = tuple(dict.fromkeys(packages))
        total = _need_bytes(result.stdout)
        if result.returncode == 0 and resolved and not total:
            # apt 3.x no longer prints "Need to get ... of archives" in
            # --simulate mode. --print-uris gives the same answer without
            # downloading anything.
            total = self._uri_bytes(names)
        return result, resolved, total

    def _uri_bytes(self, names: Sequence[str]) -> int:
        result = self._call(
            ["--print-uris", "--yes", "--no-install-recommends", "install", *names]
        )
        if result.returncode != 0:
            return 0
        total = 0
        for line in result.stdout.splitlines():
            match = URI_RE.match(line)
            if match is not None:
                total += int(match.group(1))
        return total

    def resolve(self, packages: Sequence[str]) -> Resolved:
        names = list(packages)
        if not names:
            return Resolved()
        result, resolved, total = self._resolve_once(names)
        if result.returncode == 0:
            return Resolved(packages=resolved, download_bytes=total)

        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        unknown = _unknown_targets(result.stderr)
        if unknown:
            # apt aborts the whole simulation on one unknown name and prints no
            # Inst lines. Re-run for the rest so the size stays meaningful.
            remaining = [name for name in names if _unqualified(name) not in unknown]
            if remaining:
                retry, retry_packages, retry_total = self._resolve_once(remaining)
                if retry.returncode == 0:
                    return Resolved(
                        packages=retry_packages,
                        download_bytes=retry_total,
                        unknown=unknown,
                    )
                retry_detail = (
                    (retry.stderr or retry.stdout).strip() or f"exit {retry.returncode}"
                )
                return Resolved(
                    packages=retry_packages,
                    download_bytes=retry_total,
                    unknown=unknown,
                    error=retry_detail,
                )
            return Resolved(packages=resolved, download_bytes=total, unknown=unknown, error=detail)
        return Resolved(packages=resolved, download_bytes=total, error=detail)

    def install_argv(self, packages: Sequence[str]) -> list[str]:
        return [
            self.binary,
            "install",
            "-y",
            "--no-install-recommends",
            *DPKG_OPTIONS,
            *packages,
        ]

    def remove_argv(self, packages: Sequence[str]) -> list[str]:
        # purge rather than remove: pacman -Rns removes conffiles too, and a
        # profile that is uninstalled should not leave its configuration behind.
        return [self.binary, "purge", "-y", *DPKG_OPTIONS, *packages]

    def orphans(self) -> tuple[str, ...]:
        """Packages autoremove would take: installed as dependencies, now unused."""
        result = self._call(["--simulate", "autoremove"])
        if result.returncode != 0:
            return ()
        names: list[str] = []
        for line in result.stdout.splitlines():
            if line.startswith(("Remv ", "Purg ")):
                fields = line.split()
                if len(fields) >= 2:
                    names.append(fields[1])
        return tuple(dict.fromkeys(names))


def _unqualified(name: str) -> str:
    """Strip an architecture qualifier: ``libc6:amd64`` -> ``libc6``."""
    return name.split(":", 1)[0]


def _need_bytes(stdout: str) -> int:
    match = NEED_RE.search(stdout)
    if match is None:
        return 0
    value, unit = match.groups()
    return int(float(value.replace(",", "")) * UNIT_BYTES[unit])


def _unknown_targets(stderr: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in UNABLE_RE.finditer(stderr):
        name = _unqualified(match.group(1))
        if name not in found:
            found.append(name)
    return tuple(found)


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _chunks(items: Sequence[Path], size: int) -> list[Sequence[Path]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def _parse_owners(stdout: str) -> dict[Path, str]:
    """Parse ``dpkg -S`` output: ``pkg1, pkg2: /path`` per line."""
    owned: dict[Path, str] = {}
    for line in stdout.splitlines():
        package_list, found, path_text = line.partition(": ")
        if not found or not path_text.strip():
            continue
        package = package_list.split(",", 1)[0].strip()
        if not package:
            continue
        owned[_absolute(Path(path_text.strip()))] = _unqualified(package)
    return owned
