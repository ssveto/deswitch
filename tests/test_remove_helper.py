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


def run(tmp_path: Path, profile: str, packages, executor=None):
    events: list[dict] = []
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
    assert any(event.get("code") == "pacman_failed" for event in events)


def test_parse_request_validates_names():
    assert parse_request({"profile": "kde", "packages": ["dolphin"]}) == ("kde", ("dolphin",))
    for bad in (
        {"profile": "../x", "packages": []},
        {"profile": "kde", "packages": ["--noconfirm"]},
        {"profile": "kde", "packages": "dolphin"},
        {"profile": "kde", "packages": [1]},
        [],
    ):
        with pytest.raises(RemoveError):
            parse_request(bad)
