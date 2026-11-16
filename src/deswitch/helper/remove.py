"""Revert a profile: remove exactly the packages the state file records for it.

Defence in depth: the helper runs as root with a request that came from an
unprivileged process, so every package is checked against the state file and
against the other profiles before the package manager sees it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from deswitch.core.pkg import manager_by_id
from deswitch.core.pkg.base import KNOWN_BACKENDS, PackageManager
from deswitch.core.validation import PACKAGE_RE, PROFILE_RE
from deswitch.helper.events import Emitter, null_emitter
from deswitch.helper.exec import Executor, SubprocessExecutor
from deswitch.helper.journal import Journal
from deswitch.helper.lock import LOCK_PATH, FileLock, Locked
from deswitch.helper.state import (
    LOG_DIR,
    STATE_PATH,
    ProfileState,
    State,
    StateError,
    removal_candidates,
)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_LOCKED = 3

REMOVE_RE = re.compile(r"^\((\d+)/(\d+)\)\s+removing\s+(\S+)")


class RemoveError(Exception):
    """The removal request is malformed."""


def parse_request(data: object) -> tuple[str, tuple[str, ...], str]:
    if not isinstance(data, Mapping):
        raise RemoveError("request must be a JSON object")
    profile = data.get("profile")
    if not isinstance(profile, str) or not PROFILE_RE.match(profile):
        raise RemoveError("request field 'profile' is invalid")
    packages = data.get("packages")
    if not isinstance(packages, list) or not all(isinstance(item, str) for item in packages):
        raise RemoveError("request field 'packages' must be a list of strings")
    for name in packages:
        if not PACKAGE_RE.match(name):
            raise RemoveError(f"invalid package name {name!r}")
    backend = data.get("package_manager", "arch")
    if not isinstance(backend, str) or backend not in KNOWN_BACKENDS:
        raise RemoveError(
            f"request field 'package_manager' must be one of {', '.join(KNOWN_BACKENDS)}"
        )
    return profile, tuple(packages), backend


class Remover:
    def __init__(
        self,
        profile: str,
        packages: Sequence[str],
        *,
        backend: str = "arch",
        emit: Emitter | None = None,
        executor: Executor | None = None,
        package_manager: PackageManager | None = None,
        state_path: Path = STATE_PATH,
        log_dir: Path = LOG_DIR,
        lock_path: Path = LOCK_PATH,
        dm_unit_path: Path = Path("/etc/systemd/system/display-manager.service"),
        clock: Callable[[], str] | None = None,
    ) -> None:
        self.profile = profile
        self.packages = tuple(packages)
        self.executor: Executor = executor or SubprocessExecutor()
        self.package_manager = package_manager or manager_by_id(backend)
        self.state_path = state_path
        self.lock_path = lock_path
        self.dm_unit_path = dm_unit_path
        self.clock = clock or (lambda: datetime.now(UTC).isoformat(timespec="seconds"))
        self.journal = Journal(log_dir, f"remove-{profile}", emit or null_emitter, self.clock)
        self._last_error = ""

    def run(self) -> int:
        lock = FileLock(self.lock_path)
        try:
            lock.acquire()
        except Locked:
            self.journal.emit(
                {
                    "event": "error",
                    "code": "locked",
                    "detail": f"{self.lock_path} is held by another deswitch transaction",
                }
            )
            return EXIT_LOCKED
        try:
            with self.journal:
                try:
                    return self._execute()
                except OSError as exc:
                    self.journal.record({"event": "error", "code": "io_error", "detail": str(exc)})
                    return EXIT_FAILED
        finally:
            lock.release()

    def _execute(self) -> int:
        try:
            state = State.read(self.state_path)
            entry = state.get(self.profile)
        except StateError as exc:
            return self._fail("state_unreadable", str(exc))
        if entry is None:
            return self._fail(
                "not_recorded", f"profile {self.profile!r} is not in {self.state_path}"
            )

        if self.packages:
            unknown = [name for name in self.packages if name not in entry.added]
            if unknown:
                return self._fail("refused", "not recorded for this profile: " + ", ".join(unknown))
            candidates = set(removal_candidates(state, self.profile))
            shared = [name for name in self.packages if name not in candidates]
            if shared:
                return self._fail("refused", "also owned by another profile: " + ", ".join(shared))

            self._disable_display_manager(entry)
            argv = self.package_manager.remove_argv(self.packages)
            self.journal.record(
                {
                    "event": "phase",
                    "name": "remove",
                    "state": "start",
                    "total": len(self.packages),
                }
            )
            code = self.executor.run(argv, self._on_line)
            self._cleanup_display_manager_link(entry)
            if code != EXIT_OK:
                self._restore_display_manager(entry)
                return self._fail(
                    "package_manager_failed",
                    self._last_error or f"{self.package_manager.binary} exited {code}",
                )
            self.journal.record({"event": "phase", "name": "remove", "state": "ok"})
        else:
            self.journal.record({"event": "phase", "name": "remove", "state": "skipped"})

        self._finish(state, entry)
        return EXIT_OK

    def _disable_display_manager(self, entry: ProfileState) -> None:
        """Stop systemd from pointing at a DM this transaction removes.

        Only a unit deswitch recorded as enabled, and that is actually being
        removed, is touched. A shared display manager stays enabled.
        """
        unit = entry.display_manager
        if not unit or unit not in self.packages:
            return
        unit_name = f"{unit}.service"
        self.journal.record(
            {"event": "phase", "name": "display_manager", "state": "start", "unit": unit_name}
        )
        code = self.executor.run(["systemctl", "disable", unit_name], self.journal.trace)
        if code == EXIT_OK:
            self.journal.record(
                {"event": "phase", "name": "display_manager", "state": "ok", "unit": unit_name}
            )
            return
        self.journal.record(
            {
                "event": "log",
                "line": (
                    f"warning: systemctl disable {unit_name} exited {code}; "
                    "a broken display-manager.service link will be removed instead"
                ),
            }
        )

    def _restore_display_manager(self, entry: ProfileState) -> None:
        """Undo the disable when the package manager refused the transaction."""
        unit = entry.display_manager
        if not unit or unit not in self.packages:
            return
        unit_name = f"{unit}.service"
        code = self.executor.run(["systemctl", "enable", unit_name], self.journal.trace)
        if code == EXIT_OK:
            self.journal.record(
                {
                    "event": "phase",
                    "name": "display_manager",
                    "state": "restored",
                    "unit": unit_name,
                }
            )
            return
        self.journal.record(
            {
                "event": "log",
                "line": (
                    f"warning: could not re-enable {unit_name} after the failed "
                    f"transaction (systemctl exited {code})"
                ),
            }
        )

    def _cleanup_display_manager_link(self, entry: ProfileState) -> None:
        """Remove a broken link only when it is ours and the unit is gone."""
        unit = entry.display_manager
        if not unit or unit not in self.packages:
            return
        link = self.dm_unit_path
        if not link.is_symlink():
            return
        try:
            link.resolve(strict=True)
        except OSError:
            pass
        else:
            return
        try:
            target = os.readlink(link)
        except OSError:
            return
        if Path(target).name != f"{unit}.service":
            return
        try:
            link.unlink()
        except OSError as exc:
            self.journal.record(
                {"event": "log", "line": f"warning: cannot remove {link}: {exc}"}
            )
            return
        self.journal.record(
            {
                "event": "phase",
                "name": "display_manager",
                "state": "unlinked",
                "unit": f"{unit}.service",
            }
        )

    def _on_line(self, line: str) -> None:
        self.journal.trace(line)
        match = REMOVE_RE.match(line)
        if match:
            current, total, name = match.groups()
            self.journal.record(
                {"event": "pkg", "name": name, "current": int(current), "total": int(total)}
            )
            return
        if line.startswith("error:"):
            self._last_error = line
            self.journal.record(
                {"event": "error", "code": "package_manager_output", "detail": line}
            )
            return
        if line.strip():
            self.journal.record({"event": "log", "line": line})

    def _finish(self, state: State, entry: ProfileState) -> None:
        state.put(
            self.profile,
            ProfileState(
                tier=entry.tier,
                status="removed",
                added=entry.added,
                previously_present=entry.previously_present,
                installed_at=entry.installed_at,
                snapshot=entry.snapshot,
                log=str(self.journal.path) if self.journal.path else entry.log,
                display_manager=entry.display_manager,
            ),
        )
        state.history.append(
            {
                "action": "remove",
                "profile": self.profile,
                "packages": list(self.packages),
                "at": self.clock(),
            }
        )
        state.write()
        self.journal.record({"event": "phase", "name": "state", "state": "removed"})
        self.journal.record({"event": "done", "exit": EXIT_OK, "profile": self.profile})

    def _fail(self, code: str, detail: str) -> int:
        self.journal.record({"event": "error", "code": code, "detail": detail})
        return EXIT_USAGE if code in ("refused", "not_recorded") else EXIT_FAILED
