from pathlib import Path

from deswitch.core.plan import DisplayManagerPlan, Plan, SnapshotPlan
from deswitch.helper.apply import (
    EXIT_FAILED,
    EXIT_LOCKED,
    EXIT_OK,
    EXIT_SNAPSHOT_FAILED,
    Applier,
)
from deswitch.helper.exec import RecordingExecutor
from deswitch.helper.lock import FileLock
from deswitch.helper.state import State
from fakes import FakePacman

CLOCK = "2026-01-01T00:00:00+00:00"


def plan(**overrides) -> Plan:
    values = {
        "profile": "hyprland",
        "tier": "core",
        "packages": ("hyprland", "fuzzel"),
        "created_at": CLOCK,
    }
    values.update(overrides)
    return Plan(**values)


def run(tmp_path: Path, the_plan: Plan, executor=None, **overrides):
    events: list[dict] = []
    applier = Applier(
        the_plan,
        emit=events.append,
        executor=executor or RecordingExecutor(),
        package_manager=FakePacman(),
        state_path=tmp_path / "state.json",
        log_dir=tmp_path / "log",
        lock_path=tmp_path / "lock",
        dm_unit_path=tmp_path / "display-manager.service",
        clock=lambda: CLOCK,
        **overrides,
    )
    code = applier.run()
    return code, events, State.read(tmp_path / "state.json")


def kinds(events) -> list[str]:
    return [event["event"] for event in events]


def test_success_path_runs_exactly_the_resolved_argv(tmp_path: Path):
    executor = RecordingExecutor(output=["(1/2) installing hyprland"])
    code, events, state = run(tmp_path, plan(), executor=executor)

    assert code == EXIT_OK
    assert executor.calls[0] == [
        "pacman",
        "-S",
        "--needed",
        "--noconfirm",
        "--noprogressbar",
        "--color=never",
        "--",
        "hyprland",
        "fuzzel",
    ]
    assert state.get("hyprland").status == "complete"
    assert state.get("hyprland").added == ("fuzzel", "hyprland")
    assert state.get("hyprland").installed_at == CLOCK
    assert "done" in kinds(events)


def test_progress_is_reported_per_package(tmp_path: Path):
    executor = RecordingExecutor(output=["(1/2) installing hyprland", "(2/2) upgrading fuzzel"])
    _, events, _ = run(tmp_path, plan(), executor=executor)
    packages = [event for event in events if event["event"] == "pkg"]
    assert [(p["name"], p["current"], p["total"]) for p in packages] == [
        ("hyprland", 1, 2),
        ("fuzzel", 2, 2),
    ]


def test_state_is_in_progress_before_pacman_runs(tmp_path: Path):
    seen: list[str] = []

    class Inspect(RecordingExecutor):
        def run(self, argv, on_line=None):
            if (tmp_path / "state.json").exists():
                entry = State.read(tmp_path / "state.json").get("hyprland")
                seen.append(entry.status if entry else "missing")
            return super().run(argv, on_line)

    run(tmp_path, plan(), executor=Inspect())
    assert seen == ["in_progress"]


def test_pacman_failure_leaves_incomplete_and_a_log(tmp_path: Path):
    executor = RecordingExecutor(output=["error: target not found: fuzzel"], returncode=1)
    code, events, state = run(tmp_path, plan(), executor=executor)

    assert code == 1
    assert state.get("hyprland").status == "incomplete"
    errors = [event for event in events if event["event"] == "error"]
    assert any(event["code"] == "package_manager_failed" for event in errors)
    assert any("target not found" in str(event.get("detail")) for event in errors)
    assert list((tmp_path / "log").glob("*.log"))


def test_noop_plan_skips_pacman_but_records_state(tmp_path: Path):
    executor = RecordingExecutor()
    code, events, state = run(tmp_path, plan(packages=()), executor=executor)

    assert code == EXIT_OK
    assert executor.calls == []
    assert state.get("hyprland").status == "complete"
    assert {"event": "phase", "name": "install", "state": "skipped"} in events


def test_snapshot_runs_before_the_transaction(tmp_path: Path):
    executor = RecordingExecutor(output=["Creating read-only snapshot 42"])
    the_plan = plan(snapshot=SnapshotPlan(requested=True, tool="snapper", config="root"))
    code, events, state = run(tmp_path, the_plan, executor=executor)

    assert code == EXIT_OK
    assert executor.calls[0] == [
        "snapper",
        "-c",
        "root",
        "create",
        "-d",
        "deswitch: before installing hyprland",
    ]
    assert state.get("hyprland").snapshot == "42"
    assert {"event": "phase", "name": "snapshot", "state": "ok", "id": "42"} in events


def test_snapshot_failure_aborts_before_touching_pacman(tmp_path: Path):
    executor = RecordingExecutor(returncode=[4, 0])
    the_plan = plan(snapshot=SnapshotPlan(requested=True, tool="snapper", config="root"))
    code, events, state = run(tmp_path, the_plan, executor=executor)

    assert code == EXIT_SNAPSHOT_FAILED
    assert len(executor.calls) == 1
    assert state.get("hyprland") is None
    assert any(event.get("code") == "snapshot_failed" for event in events)


def test_snapshot_can_be_disabled(tmp_path: Path):
    executor = RecordingExecutor()
    the_plan = plan(snapshot=SnapshotPlan(requested=True, tool="snapper", config="root"))
    _, events, _ = run(tmp_path, the_plan, executor=executor, snapshot_enabled=False)
    assert {
        "event": "phase",
        "name": "snapshot",
        "state": "skipped",
        "reason": "disabled",
    } in events


def test_second_instance_fails_fast_on_the_lock(tmp_path: Path):
    lock = FileLock(tmp_path / "lock")
    lock.acquire()
    try:
        code, events, state = run(tmp_path, plan())
    finally:
        lock.release()
    assert code == EXIT_LOCKED
    assert any(event.get("code") == "locked" for event in events)
    assert state.get("hyprland") is None


def test_existing_display_manager_is_kept(tmp_path: Path):
    executor = RecordingExecutor()
    the_plan = plan(display_manager=DisplayManagerPlan(existing="greetd"))
    _, events, _ = run(tmp_path, the_plan, executor=executor)
    assert all("systemctl" not in call for call in executor.calls)
    assert {
        "event": "phase",
        "name": "display_manager",
        "state": "kept",
        "existing": "greetd",
    } in events


def test_display_manager_is_enabled_only_when_absent(tmp_path: Path):
    executor = RecordingExecutor()
    the_plan = plan(display_manager=DisplayManagerPlan(enable="sddm"))
    code, _, _ = run(tmp_path, the_plan, executor=executor)
    assert code == EXIT_OK
    assert executor.calls[-1] == ["systemctl", "enable", "sddm.service"]


def test_an_enabled_display_manager_is_recorded_for_removal(tmp_path: Path):
    the_plan = plan(display_manager=DisplayManagerPlan(enable="sddm"))
    code, _, state = run(tmp_path, the_plan, executor=RecordingExecutor())

    assert code == EXIT_OK
    assert state.get("hyprland").display_manager == "sddm"


def test_a_kept_display_manager_is_not_recorded(tmp_path: Path):
    the_plan = plan(display_manager=DisplayManagerPlan(existing="greetd"))
    _, _, state = run(tmp_path, the_plan, executor=RecordingExecutor())

    assert state.get("hyprland").display_manager is None


def test_noop_plan_still_enables_the_display_manager(tmp_path: Path):
    executor = RecordingExecutor()
    the_plan = plan(packages=(), display_manager=DisplayManagerPlan(enable="sddm"))
    code, _, _ = run(tmp_path, the_plan, executor=executor)
    assert code == EXIT_OK
    assert executor.calls[-1] == ["systemctl", "enable", "sddm.service"]


def test_display_manager_appearing_after_the_plan_aborts(tmp_path: Path):
    target = tmp_path / "gdm.service"
    target.write_text("[Unit]\n")
    (tmp_path / "display-manager.service").symlink_to(target)
    executor = RecordingExecutor()
    the_plan = plan(display_manager=DisplayManagerPlan(enable="sddm"))

    code, events, state = run(tmp_path, the_plan, executor=executor)

    assert code == EXIT_FAILED
    assert executor.calls == []
    assert state.get("hyprland") is None
    assert any(event.get("code") == "display_manager_appeared" for event in events)


def test_enabling_the_same_display_manager_is_idempotent(tmp_path: Path):
    target = tmp_path / "sddm.service"
    target.write_text("[Unit]\n")
    (tmp_path / "display-manager.service").symlink_to(target)
    executor = RecordingExecutor()
    the_plan = plan(display_manager=DisplayManagerPlan(enable="sddm"))

    code, _, _ = run(tmp_path, the_plan, executor=executor)

    assert code == EXIT_OK
    assert executor.calls[-1] == ["systemctl", "enable", "sddm.service"]


def test_replacing_and_hooks_are_surfaced(tmp_path: Path):
    executor = RecordingExecutor(
        output=[":: replacing foo with bar", ":: Running post-transaction hooks..."]
    )
    _, events, _ = run(tmp_path, plan(), executor=executor)
    assert any(event["event"] == "replacing" for event in events)
    assert {"event": "hooks", "state": "start"} in events


def test_reinstall_merges_added_packages(tmp_path: Path):
    run(tmp_path, plan(packages=("hyprland",)))
    _, _, state = run(tmp_path, plan(packages=("fuzzel",)))
    assert state.get("hyprland").added == ("fuzzel", "hyprland")


def test_previously_present_packages_are_not_recorded_as_added(tmp_path: Path):
    the_plan = plan(packages=("hyprland", "fuzzel"), previously_present=("hyprland",))
    _, _, state = run(tmp_path, the_plan)
    assert state.get("hyprland").added == ("fuzzel",)
    assert state.get("hyprland").previously_present == ("hyprland",)


def test_applier_follows_the_backend_named_in_the_plan(tmp_path: Path):
    applier = Applier(
        plan(package_manager="apt"),
        executor=RecordingExecutor(),
        state_path=tmp_path / "state.json",
        log_dir=tmp_path / "log",
        lock_path=tmp_path / "lock",
        dm_unit_path=tmp_path / "display-manager.service",
    )
    assert applier.package_manager.id == "apt"
    assert applier.package_manager.binary == "apt-get"
