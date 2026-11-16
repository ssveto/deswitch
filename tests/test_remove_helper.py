from pathlib import Path

import pytest

from deswitch.helper.exec import RecordingExecutor
from deswitch.helper.remove import EXIT_OK, EXIT_USAGE, RemoveError, Remover, parse_request
from deswitch.helper.state import ProfileState, State
from fakes import FakePacman

CLOCK = "2026-01-01T00:00:00+00:00"


def seeded(tmp_path: Path) -> Path:
    path = tmp_path / "state.json"
    state = State(path=path)
    state.put("kde", ProfileState(tier="core", status="complete", added=("dolphin", "kate")))
    state.put("gnome", ProfileState(tier="core", status="complete", added=("nautilus", "kate")))
    state.write()
    return path


def run(tmp_path: Path, profile: str, packages, executor=None, dm_unit_path=None):
    events: list[dict] = []
    extra = {"dm_unit_path": dm_unit_path} if dm_unit_path is not None else {}
    remover = Remover(
        profile,
        packages,
        emit=events.append,
        executor=executor or RecordingExecutor(),
        package_manager=FakePacman(),
        state_path=tmp_path / "state.json",
        log_dir=tmp_path / "log",
        lock_path=tmp_path / "lock",
        clock=lambda: CLOCK,
        **extra,
    )
    code = remover.run()
    return code, events, State.read(tmp_path / "state.json")


def test_removes_only_what_was_recorded(tmp_path: Path):
    seeded(tmp_path)
    executor = RecordingExecutor(output=["(1/2) removing dolphin"])
    code, events, state = run(tmp_path, "kde", ("dolphin",), executor=executor)

    assert code == EXIT_OK
    assert executor.calls[0] == [
        "pacman",
        "-Rns",
        "--noconfirm",
        "--noprogressbar",
        "--color=never",
        "--",
        "dolphin",
    ]
    assert state.get("kde").status == "removed"
    assert state.history[-1]["action"] == "remove"
    assert "done" in [event["event"] for event in events]


def test_refuses_packages_not_recorded_for_the_profile(tmp_path: Path):
    seeded(tmp_path)
    executor = RecordingExecutor()
    code, events, state = run(tmp_path, "kde", ("hyprland",), executor=executor)

    assert code == EXIT_USAGE
    assert executor.calls == []
    assert state.get("kde").status == "complete"
    assert any(event.get("code") == "refused" for event in events)


def test_refuses_packages_shared_with_another_profile(tmp_path: Path):
    seeded(tmp_path)
    executor = RecordingExecutor()
    code, events, _ = run(tmp_path, "kde", ("kate",), executor=executor)

    assert code == EXIT_USAGE
    assert executor.calls == []
    assert any("another profile" in str(event.get("detail")) for event in events)


def test_unknown_profile_is_an_error(tmp_path: Path):
    seeded(tmp_path)
    code, events, _ = run(tmp_path, "niri", ())
    assert code == EXIT_USAGE
    assert any(event.get("code") == "not_recorded" for event in events)


def test_empty_removal_only_updates_state(tmp_path: Path):
    seeded(tmp_path)
    executor = RecordingExecutor()
    code, _, state = run(tmp_path, "kde", (), executor=executor)

    assert code == EXIT_OK
    assert executor.calls == []
    assert state.get("kde").status == "removed"


def test_pacman_failure_leaves_the_profile_installed(tmp_path: Path):
    seeded(tmp_path)
    executor = RecordingExecutor(output=["error: failed to commit transaction"], returncode=1)
    code, events, state = run(tmp_path, "kde", ("dolphin",), executor=executor)

    assert code == 1
    assert state.get("kde").status == "complete"
    assert any(event.get("code") == "package_manager_failed" for event in events)


def test_parse_request_validates_names():
    assert parse_request({"profile": "kde", "packages": ["dolphin"]}) == (
        "kde",
        ("dolphin",),
        "arch",
    )
    for bad in (
        {"profile": "../x", "packages": []},
        {"profile": "kde", "packages": ["--noconfirm"]},
        {"profile": "kde", "packages": "dolphin"},
        {"profile": "kde", "packages": [1]},
        {"profile": "kde", "packages": [], "package_manager": "zypper"},
        [],
    ):
        with pytest.raises(RemoveError):
            parse_request(bad)


def seeded_dm(tmp_path: Path) -> Path:
    path = tmp_path / "state.json"
    state = State(path=path)
    state.put(
        "kde",
        ProfileState(
            tier="core",
            status="complete",
            added=("dolphin", "sddm"),
            display_manager="sddm",
        ),
    )
    state.write()
    return path


def test_removing_the_display_manager_disables_it_then_unlinks_a_broken_link(tmp_path: Path):
    seeded_dm(tmp_path)
    link = tmp_path / "display-manager.service"
    link.symlink_to(tmp_path / "missing" / "sddm.service")
    executor = RecordingExecutor()

    code, events, state = run(
        tmp_path, "kde", ("dolphin", "sddm"), executor=executor, dm_unit_path=link
    )

    assert code == EXIT_OK
    assert executor.calls[0] == ["systemctl", "disable", "sddm.service"]
    assert executor.calls[1][0] == "pacman"
    assert not link.exists()
    assert state.get("kde").status == "removed"
    assert state.get("kde").display_manager == "sddm"
    phases = [
        (event.get("name"), event.get("state"))
        for event in events
        if event.get("event") == "phase" and event.get("name") == "display_manager"
    ]
    assert ("display_manager", "start") in phases
    assert ("display_manager", "ok") in phases
    assert ("display_manager", "unlinked") in phases


def test_a_shared_display_manager_is_not_disabled(tmp_path: Path):
    seeded_dm(tmp_path)
    link = tmp_path / "display-manager.service"
    link.symlink_to(tmp_path / "missing" / "sddm.service")
    executor = RecordingExecutor()

    # sddm is not in this transaction: another profile keeps it.
    code, _, _ = run(tmp_path, "kde", ("dolphin",), executor=executor, dm_unit_path=link)

    assert code == EXIT_OK
    assert all("systemctl" not in call for call in executor.calls)
    assert link.is_symlink()


def test_a_broken_link_to_another_unit_is_left_alone(tmp_path: Path):
    seeded_dm(tmp_path)
    link = tmp_path / "display-manager.service"
    link.symlink_to(tmp_path / "missing" / "gdm.service")
    executor = RecordingExecutor()

    code, _, _ = run(
        tmp_path, "kde", ("dolphin", "sddm"), executor=executor, dm_unit_path=link
    )

    assert code == EXIT_OK
    assert link.is_symlink()


def test_a_valid_display_manager_link_is_not_removed(tmp_path: Path):
    seeded_dm(tmp_path)
    unit = tmp_path / "sddm.service"
    unit.write_text("[Unit]\n")
    link = tmp_path / "display-manager.service"
    link.symlink_to(unit)
    executor = RecordingExecutor()

    code, _, _ = run(
        tmp_path, "kde", ("dolphin", "sddm"), executor=executor, dm_unit_path=link
    )

    assert code == EXIT_OK
    assert link.is_symlink()


def test_no_recorded_display_manager_means_no_systemctl(tmp_path: Path):
    seeded(tmp_path)
    link = tmp_path / "display-manager.service"
    link.symlink_to(tmp_path / "missing" / "sddm.service")
    executor = RecordingExecutor()

    code, _, _ = run(tmp_path, "kde", ("dolphin",), executor=executor, dm_unit_path=link)

    assert code == EXIT_OK
    assert all("systemctl" not in call for call in executor.calls)
    assert link.is_symlink()


class SequenceExecutor:
    """Returns one canned code per call, in order."""

    def __init__(self, codes):
        self.codes = list(codes)
        self.calls: list[list[str]] = []

    def run(self, argv, on_line=None):
        self.calls.append(list(argv))
        return self.codes.pop(0)


def test_a_failed_removal_re_enables_the_display_manager(tmp_path: Path):
    seeded_dm(tmp_path)
    unit = tmp_path / "sddm.service"
    unit.write_text("[Unit]\n")
    link = tmp_path / "display-manager.service"
    link.symlink_to(unit)
    executor = SequenceExecutor([0, 1, 0])  # disable, pacman fails, enable

    code, events, state = run(
        tmp_path, "kde", ("dolphin", "sddm"), executor=executor, dm_unit_path=link
    )

    assert code == 1
    assert executor.calls[0] == ["systemctl", "disable", "sddm.service"]
    assert executor.calls[1][0] == "pacman"
    assert executor.calls[2] == ["systemctl", "enable", "sddm.service"]
    assert state.get("kde").status == "complete"
    assert any(event.get("state") == "restored" for event in events)


def test_remover_follows_the_requested_backend(tmp_path: Path):
    remover = Remover(
        "kde",
        (),
        backend="apt",
        executor=RecordingExecutor(),
        state_path=tmp_path / "state.json",
        log_dir=tmp_path / "log",
        lock_path=tmp_path / "lock",
    )
    assert remover.package_manager.id == "apt"
    assert remover.package_manager.binary == "apt-get"
