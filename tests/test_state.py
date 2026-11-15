import json
from pathlib import Path

import pytest

from deswitch.helper.state import (
    ProfileState,
    State,
    StateError,
    removal_candidates,
    shared_packages,
)


def entry(tier: str = "core", status: str = "complete", added=("a", "b")) -> ProfileState:
    return ProfileState(tier=tier, status=status, added=tuple(added))


def test_round_trip(tmp_path: Path):
    state = State(path=tmp_path / "state.json")
    state.put("kde", entry(added=("dolphin", "kate")))
    state.history.append({"action": "install", "profile": "kde"})
    state.write()

    restored = State.read(state.path)
    assert restored.get("kde") == state.get("kde")
    assert restored.history == state.history


def test_missing_state_file_is_empty_not_an_error(tmp_path: Path):
    state = State.read(tmp_path / "nope.json")
    assert state.profiles == {}
    assert state.history == []


def test_write_is_atomic_and_leaves_no_temp_file(tmp_path: Path):
    state = State(path=tmp_path / "state.json")
    state.put("kde", entry())
    state.write()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["state.json"]
    assert json.loads((tmp_path / "state.json").read_text())["profiles"]["kde"]["status"] == (
        "complete"
    )


def test_corrupt_file_raises_with_path(tmp_path: Path):
    path = tmp_path / "state.json"
    path.write_text("{not json")
    with pytest.raises(StateError, match="state.json"):
        State.read(path)


def test_unsupported_version_is_rejected(tmp_path: Path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"version": 99, "profiles": {}}))
    with pytest.raises(StateError, match="version"):
        State.read(path)


def test_unknown_status_is_rejected(tmp_path: Path):
    path = tmp_path / "state.json"
    payload = {"version": 1, "profiles": {"kde": {"tier": "core", "status": "?"}}}
    path.write_text(json.dumps(payload))
    with pytest.raises(StateError, match="status"):
        State.read(path)


def test_in_progress_survives_a_reload(tmp_path: Path):
    state = State(path=tmp_path / "state.json")
    state.put("kde", entry(status="in_progress"))
    state.write()
    assert State.read(state.path).get("kde").status == "in_progress"


def test_removal_candidates_skip_packages_shared_with_another_profile():
    state = State()
    state.put("kde", entry(added=("dolphin", "plasma-desktop", "noto-fonts")))
    state.put("gnome", entry(added=("noto-fonts", "nautilus")))
    assert removal_candidates(state, "kde") == ("dolphin", "plasma-desktop")
    assert shared_packages(state, "kde") == ("noto-fonts",)


def test_removal_candidates_protect_other_profiles_previously_present_packages():
    state = State()
    state.put("kde", entry(added=("dolphin", "sddm")))
    state.put(
        "gnome",
        ProfileState(
            tier="core",
            status="complete",
            added=("nautilus",),
            previously_present=("sddm",),
        ),
    )

    assert removal_candidates(state, "kde") == ("dolphin",)
    assert shared_packages(state, "kde") == ("sddm",)


def test_removed_profiles_do_not_protect_packages():
    state = State()
    state.put("kde", entry(added=("dolphin", "noto-fonts")))
    state.put("gnome", entry(added=("noto-fonts",), status="removed"))
    assert removal_candidates(state, "kde") == ("dolphin", "noto-fonts")


def test_removal_candidates_require_a_recorded_profile():
    with pytest.raises(StateError, match="not recorded"):
        removal_candidates(State(), "kde")


def test_previously_present_is_never_a_removal_candidate():
    state = State()
    state.put(
        "kde",
        ProfileState(
            tier="core", status="complete", added=("dolphin",), previously_present=("hyprland",)
        ),
    )
    assert removal_candidates(state, "kde") == ("dolphin",)
