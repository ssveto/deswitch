"""Execute a plan. The only place in deswitch that changes the system.

Order matters: the state file is written with ``in_progress`` *before* the
package manager runs, so a killed process is visible on the next start. A clean
failure is recorded as ``incomplete``; a SIGKILL naturally leaves ``in_progress``.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from deswitch.core.detect import DISPLAY_MANAGER_UNIT
from deswitch.core.pkg import manager_by_id
from deswitch.core.pkg.base import PackageManager
from deswitch.core.plan import DisplayManagerPlan, Plan, SnapshotPlan
from deswitch.helper.events import Emitter, null_emitter
from deswitch.helper.exec import Executor, SubprocessExecutor
from deswitch.helper.journal import Journal
from deswitch.helper.lock import LOCK_PATH, FileLock, Locked
from deswitch.helper.state import LOG_DIR, STATE_PATH, ProfileState, State

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_LOCKED = 3
EXIT_SNAPSHOT_FAILED = 4

PKG_RE = re.compile(r"^\((\d+)/(\d+)\)\s+(?:installing|upgrading|reinstalling|downgrading)\s+(\S+)")
SNAPSHOT_ID_RE = re.compile(r"(?:snapshot|number)\D*(\d+)", re.IGNORECASE)


class Applier:
    def __init__(
        self,
        plan: Plan,
        *,
        emit: Emitter | None = None,
        executor: Executor | None = None,
        package_manager: PackageManager | None = None,
        state_path: Path = STATE_PATH,
        log_dir: Path = LOG_DIR,
        lock_path: Path = LOCK_PATH,
        dm_unit_path: Path = DISPLAY_MANAGER_UNIT,
        snapshot_enabled: bool = True,
        clock: Callable[[], str] | None = None,
    ) -> None:
        self.plan = plan
        self.executor: Executor = executor or SubprocessExecutor()
        self.package_manager = package_manager or manager_by_id(plan.package_manager)
        self.state_path = state_path
        self.lock_path = lock_path
        self.dm_unit_path = dm_unit_path
        self.snapshot_enabled = snapshot_enabled and plan.snapshot.requested
        self.clock = clock or (lambda: datetime.now(UTC).isoformat(timespec="seconds"))
        self.journal = Journal(log_dir, plan.profile, emit or null_emitter, self.clock)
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
            return self._run_locked()
        finally:
            lock.release()

    def _run_locked(self) -> int:
        self.journal.record(
            {
                "event": "plan",
                "state": "accepted",
                "profile": self.plan.profile,
                "tier": self.plan.tier,
                "packages": len(self.plan.packages),
            }
        )
        with self.journal:
            try:
                return self._execute()
            except OSError as exc:
                self.journal.record({"event": "error", "code": "io_error", "detail": str(exc)})
                return EXIT_FAILED

    # -- steps -------------------------------------------------------------

    def _execute(self) -> int:
        # Re-check before the snapshot and the transaction: a display manager may
        # have appeared while the user was reading the confirmation prompt.
        conflict = self._display_manager_conflict()
        if conflict is not None:
            return self._reject_display_manager(conflict)

        snapshot_ok, snapshot_id = self._prepare_snapshot()
        if not snapshot_ok:
            return EXIT_SNAPSHOT_FAILED

        state = State.read(self.state_path)
        previous = state.get(self.plan.profile)
        added = set(previous.added) if previous else set()
        already_present = set(self.plan.previously_present)
        added.update(name for name in self.plan.packages if name not in already_present)
        display_manager = self.plan.display_manager.enable
        if display_manager is None and previous is not None:
            display_manager = previous.display_manager
        state.put(
            self.plan.profile,
            ProfileState(
                tier=self.plan.tier,
                status="in_progress",
                added=tuple(sorted(added)),
                previously_present=self.plan.previously_present,
                snapshot=snapshot_id,
                log=str(self.journal.path) if self.journal.path else None,
                display_manager=display_manager,
            ),
        )
        state.write()
        self.journal.record({"event": "phase", "name": "state", "state": "in_progress"})

        if self.plan.packages:
            code = self._install()
            if code != EXIT_OK:
                self._mark(state, "incomplete")
                return code
        else:
            self.journal.record({"event": "phase", "name": "install", "state": "skipped"})

        code = self._enable_display_manager()
        if code != EXIT_OK:
            self._mark(state, "incomplete")
            return code

        self._mark(state, "complete")
        self.journal.record({"event": "done", "exit": EXIT_OK, "profile": self.plan.profile})
        return EXIT_OK

    def _mark(self, state: State, status: str) -> None:
        entry = state.get(self.plan.profile)
        if entry is None:
            return
        updated = ProfileState(
            tier=entry.tier,
            status=status,
            added=entry.added,
            previously_present=entry.previously_present,
            installed_at=self.clock() if status == "complete" else entry.installed_at,
            snapshot=entry.snapshot,
            log=entry.log,
            display_manager=entry.display_manager,
        )
        state.put(self.plan.profile, updated)
        state.write()
        self.journal.record({"event": "phase", "name": "state", "state": status})

    def _prepare_snapshot(self) -> tuple[bool, str | None]:
        plan: SnapshotPlan = self.plan.snapshot
        if not plan.requested:
            self.journal.record(
                {
                    "event": "phase",
                    "name": "snapshot",
                    "state": "skipped",
                    "reason": "unavailable",
                }
            )
            return True, None
        if not self.snapshot_enabled:
            self.journal.record(
                {"event": "phase", "name": "snapshot", "state": "skipped", "reason": "disabled"}
            )
            return True, None

        argv = snapshot_argv(plan, self.plan.profile)
        self.journal.record(
            {"event": "phase", "name": "snapshot", "state": "start", "tool": plan.tool}
        )
        lines: list[str] = []

        def collect(line: str) -> None:
            lines.append(line)
            self.journal.trace(line)

        code = self.executor.run(argv, collect)
        if code != EXIT_OK:
            self.journal.record(
                {
                    "event": "error",
                    "code": "snapshot_failed",
                    "detail": f"{plan.tool} exited {code}; aborting because the safety net failed",
                }
            )
            return False, None
        snapshot_id = _snapshot_id(lines)
        self.journal.record(
            {"event": "phase", "name": "snapshot", "state": "ok", "id": snapshot_id}
        )
        return True, snapshot_id

    def _install(self) -> int:
        argv = self.package_manager.install_argv(self.plan.packages)
        self.journal.record(
            {
                "event": "phase",
                "name": "install",
                "state": "start",
                "total": len(self.plan.packages),
            }
        )
        code = self.executor.run(argv, self._on_install_line)
        if code != EXIT_OK:
            detail = self._last_error or f"{self.package_manager.binary} exited {code}"
            self.journal.record(
                {"event": "error", "code": "package_manager_failed", "detail": detail}
            )
            return EXIT_FAILED
        self.journal.record({"event": "phase", "name": "install", "state": "ok"})
        return EXIT_OK

    def _on_install_line(self, line: str) -> None:
        self.journal.trace(line)
        match = PKG_RE.match(line)
        if match:
            current, total, name = match.groups()
            self.journal.record(
                {"event": "pkg", "name": name, "current": int(current), "total": int(total)}
            )
            return
        if line.startswith(":: replacing"):
            self.journal.record({"event": "replacing", "line": line})
            return
        if line.startswith(":: Running post-transaction hooks"):
            self.journal.record({"event": "hooks", "state": "start"})
            return
        if line.startswith("error:"):
            self._last_error = line
            self.journal.record(
                {"event": "error", "code": "package_manager_output", "detail": line}
            )
            return
        if line.strip():
            self.journal.record({"event": "log", "line": line})

    def _display_manager_conflict(self) -> str | None:
        plan: DisplayManagerPlan = self.plan.display_manager
        if not plan.enable or not self.dm_unit_path.exists():
            return None
        current = self.dm_unit_path.resolve().name.removesuffix(".service")
        if current == plan.enable:
            return None
        return current

    def _reject_display_manager(self, current: str) -> int:
        self.journal.record(
            {
                "event": "error",
                "code": "display_manager_appeared",
                "detail": (
                    f"{self.dm_unit_path} now points to {current}; "
                    "refusing to replace an active display manager"
                ),
            }
        )
        return EXIT_FAILED

    def _enable_display_manager(self) -> int:
        plan: DisplayManagerPlan = self.plan.display_manager
        if not plan.enable:
            if plan.existing:
                self.journal.record(
                    {
                        "event": "phase",
                        "name": "display_manager",
                        "state": "kept",
                        "existing": plan.existing,
                    }
                )
            return EXIT_OK
        conflict = self._display_manager_conflict()
        if conflict is not None:
            return self._reject_display_manager(conflict)
        unit = f"{plan.enable}.service"
        self.journal.record(
            {"event": "phase", "name": "display_manager", "state": "start", "unit": unit}
        )
        code = self.executor.run(["systemctl", "enable", unit], self.journal.trace)
        if code != EXIT_OK:
            self.journal.record(
                {
                    "event": "error",
                    "code": "display_manager_failed",
                    "detail": f"systemctl enable {unit} exited {code}",
                }
            )
            return EXIT_FAILED
        self.journal.record({"event": "phase", "name": "display_manager", "state": "ok"})
        return EXIT_OK


def snapshot_argv(plan: SnapshotPlan, profile: str) -> list[str]:
    description = f"deswitch: before installing {profile}"
    if plan.tool == "snapper":
        return ["snapper", "-c", plan.config or "root", "create", "-d", description]
    return ["timeshift", "--create", "--scripted", "--comments", description]


def _snapshot_id(lines: list[str]) -> str | None:
    for line in lines:
        match = SNAPSHOT_ID_RE.search(line)
        if match:
            return match.group(1)
    return None
