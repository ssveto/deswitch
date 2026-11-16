"""pacman backend.

Every command is read-only except :meth:`install_argv` and
:meth:`remove_argv`, which only *build* an argv — running it is the helper's job.

All output parsing is done under ``LC_ALL=C``. pacman is gettext-localised:
``%s is owned by %s`` becomes ``%s ist in %s enthalten`` in German, and the
``target not found`` error is translated too. Parsing English markers without
forcing the locale works only on English systems.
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

TARGET_NOT_FOUND_RE = re.compile(r"target not found:\s*(\S+)")
PACKAGE_NOT_FOUND_RE = re.compile(r"package ['\"]?([^'\"\s]+)['\"]? was not found")

# `pacman -Qo` takes one path per argument. Batch them: one process per few
# hundred paths instead of one per desktop entry. 256 keeps a single argv well
# below ARG_MAX even for long paths, and makes failures cheap to retry by chunk.
OWNERS_CHUNK = 256


class Pacman:
    id = "arch"
    binary = "pacman"

    def __init__(self, runner: Runner | None = None, which: Which | None = None) -> None:
        self._run: Runner = runner or subprocess.run
        self._which: Which = which or shutil.which
        self._groups_cache: dict[str, tuple[str, ...]] | None = None

    def _call(self, args: Sequence[str]) -> subprocess.CompletedProcess:
        try:
            return self._run(
                list(args),
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
                stdin=subprocess.DEVNULL,
                env={**os.environ, "LC_ALL": "C", "LANG": "C"},
            )
        except subprocess.TimeoutExpired as exc:
            raise PackageManagerError(f"{self.binary} timed out") from exc
        except OSError as exc:
            raise PackageManagerError(f"{self.binary}: {exc}") from exc

    def is_available(self) -> bool:
        return self._which(self.binary) is not None

    def installed(self, packages: Sequence[str]) -> frozenset[str]:
        names = list(packages)
        if not names:
            return frozenset()
        # `pacman -T` prints the names that are *not* satisfied. rc 127 means at
        # least one target is unknown, which is a normal answer here. Any other
        # failure must not be read as "everything is installed": an empty stdout
        # would otherwise turn into a full set.
        result = self._call([self.binary, "-T", "--", *names])
        if result.returncode not in (0, 127):
            detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
            raise PackageManagerError(f"{self.binary} -T failed: {detail}")
        if result.returncode == 127 and not result.stdout.strip():
            detail = (result.stderr or result.stdout).strip() or "unknown package"
            raise PackageManagerError(f"{self.binary} -T failed: {detail}")
        missing = set(result.stdout.split())
        return frozenset(name for name in names if name not in missing)

    def owner(self, path: Path) -> str | None:
        absolute = _absolute(path)
        return self.owners([absolute]).get(absolute)

    def owners(self, paths: Sequence[Path]) -> Mapping[Path, str]:
        """Map each owned path to its package, in as few pacman calls as possible.

        ``pacman -Qo`` prints ``<path> is owned by <package> <version>`` for the
        paths it knows and an error on stderr for the rest, exiting 1. A non-zero
        exit is therefore a normal answer, not a failure: stdout is parsed
        regardless of the exit code, and stdout is the only source of truth for
        what is owned.

        Keys are absolute lexical paths so callers can look paths up without
        worrying about ``..`` or a relative argument.
        """
        unique: dict[Path, None] = {}
        for path in paths:
            unique.setdefault(_absolute(path), None)
        if not unique:
            return {}

        owned: dict[Path, str] = {}
        for chunk in _chunks(list(unique), OWNERS_CHUNK):
            result = self._call([self.binary, "-Qo", "--", *(str(path) for path in chunk)])
            owned.update(_parse_owners(result.stdout))
        return owned

    @staticmethod
    def _parse_resolve(stdout: str) -> tuple[tuple[str, ...], int]:
        packages: list[str] = []
        total = 0
        for line in stdout.splitlines():
            fields = line.split()
            if not fields or line.startswith(("warning:", "error:", "::")):
                continue
            if len(fields) >= 2 and fields[1].isdigit():
                packages.append(fields[0])
                total += int(fields[1])
            elif len(fields) == 1:
                packages.append(fields[0])
        return tuple(packages), total

    @staticmethod
    def _unknown_targets(stderr: str, stdout: str) -> tuple[str, ...]:
        text = "\n".join(part for part in (stderr, stdout) if part)
        found: list[str] = []
        for pattern in (TARGET_NOT_FOUND_RE, PACKAGE_NOT_FOUND_RE):
            for match in pattern.finditer(text):
                name = match.group(1)
                if name not in found:
                    found.append(name)
        return tuple(found)

    def groups(self) -> Mapping[str, tuple[str, ...]]:
        """Return ``group -> members`` from the sync database.

        ``pacman -Sg`` with no arguments prints group names only; one more call
        with all of them prints ``group member`` lines. Two calls are cheaper
        and more reliable than asking once per profile seed.
        """
        if self._groups_cache is not None:
            return self._groups_cache

        names_result = self._call([self.binary, "-Sg"])
        if names_result.returncode != 0:
            detail = (names_result.stderr or names_result.stdout).strip()
            raise PackageManagerError(f"{self.binary} -Sg failed: {detail or 'unknown error'}")
        names = names_result.stdout.split()
        if not names:
            self._groups_cache = {}
            return self._groups_cache

        result = self._call([self.binary, "-Sg", *names])
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise PackageManagerError(f"{self.binary} -Sg failed: {detail or 'unknown error'}")

        found: dict[str, list[str]] = {}
        for line in result.stdout.splitlines():
            fields = line.split()
            if len(fields) >= 2:
                found.setdefault(fields[0], []).append(fields[1])
        self._groups_cache = {group: tuple(members) for group, members in found.items()}
        return self._groups_cache

    def _resolve_once(
        self, names: Sequence[str]
    ) -> tuple[subprocess.CompletedProcess, tuple[str, ...], int]:
        result = self._call(
            [
                self.binary,
                "-Sp",
                "--needed",
                "--noconfirm",
                "--color=never",
                "--print-format",
                "%n %s",
                "--",
                *names,
            ]
        )
        packages, total = self._parse_resolve(result.stdout)
        return result, packages, total

    def resolve(self, packages: Sequence[str]) -> Resolved:
        names = list(packages)
        if not names:
            return Resolved()
        result, resolved, total = self._resolve_once(names)
        if result.returncode == 0:
            return Resolved(packages=resolved, download_bytes=total)

        detail = (result.stderr or result.stdout).strip() or f"exit {result.returncode}"
        unknown = self._unknown_targets(result.stderr, result.stdout)
        if unknown:
            # pacman aborts the whole -Sp on one unknown target and prints no
            # package lines. Re-run for the names we know are valid so the plan
            # can show the real size and list the bad names separately.
            remaining = [name for name in names if name not in unknown]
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
            return Resolved(
                packages=resolved,
                download_bytes=total,
                unknown=unknown,
                error=detail,
            )
        return Resolved(packages=resolved, download_bytes=total, error=detail)

    def install_argv(self, packages: Sequence[str]) -> list[str]:
        return [
            self.binary,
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
            self.binary,
            "-Rns",
            "--noconfirm",
            "--noprogressbar",
            "--color=never",
            "--",
            *packages,
        ]

    def orphans(self) -> tuple[str, ...]:
        """Packages installed as dependencies that nothing requires any more."""
        result = self._call([self.binary, "-Qtdq"])
        if result.returncode != 0:
            return ()
        return tuple(result.stdout.split())


def _absolute(path: Path) -> Path:
    return Path(os.path.abspath(os.fspath(path)))


def _chunks(items: Sequence[Path], size: int) -> list[Sequence[Path]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def _parse_owners(stdout: str) -> dict[Path, str]:
    marker = " is owned by "
    owned: dict[Path, str] = {}
    for line in stdout.splitlines():
        path_text, found, rest = line.partition(marker)
        if not found or not path_text.strip():
            continue
        fields = rest.split()
        if not fields:
            continue
        owned[_absolute(Path(path_text.strip()))] = fields[0]
    return owned
