from pathlib import Path

import pytest

from deswitch import cli
from deswitch.core.detect import System
from deswitch.core.pkg.base import PackageManagerError
from deswitch.helper.state import ProfileState, State
from fakes import FakePacman

SYSTEM = System(
    os_id="endeavouros",
    family=("endeavouros", "arch"),
    display_manager="greetd",
    sessions={"Hyprland": ("/usr/share/wayland-sessions/hyprland.desktop",)},
    launchers=("fuzzel",),
    root_fs="btrfs",
    snapshot_tools=("snapper",),
    current_desktop="Hyprland",
)


@pytest.fixture
def system(monkeypatch):
    monkeypatch.setattr(cli, "detect", lambda: SYSTEM)
    return SYSTEM


@pytest.fixture
def no_elevation(monkeypatch):
    calls: list[tuple] = []

    def fake_elevate(verb, payload, extra=()):
        calls.append((verb, payload, tuple(extra)))
        return 0

    monkeypatch.setattr(cli, "_elevate", fake_elevate)
    return calls


def test_no_args_prints_help(capsys):
    assert cli.main([]) == 2
    assert "usage: deswitch" in capsys.readouterr().out


def test_probe_via_cli(tmp_path: Path, capsys):
    assert cli.main(["probe", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "wrote 3 probe entries" in out
    assert "KRunner" in out
    assert len(list(tmp_path.glob("deswitch-probe-*.desktop"))) == 3

    assert cli.main(["probe", "--clean", "--dir", str(tmp_path)]) == 0
    assert "removed" in capsys.readouterr().out
    assert list(tmp_path.glob("deswitch-probe-*.desktop")) == []


def test_probe_clean_when_nothing_to_do(tmp_path: Path, capsys):
    assert cli.main(["probe", "--clean", "--dir", str(tmp_path)]) == 0
    assert "no probe entries found" in capsys.readouterr().out


def test_detect_runs(capsys):
    assert cli.main(["detect"]) == 0
    out = capsys.readouterr().out
    assert "profiles" in out
    assert "display manager" in out


def test_unknown_profile_exits_1(capsys, system):
    assert cli.main(["plan", "xfce"]) == 1
    assert "unknown profile" in capsys.readouterr().err


def test_apps_sync_is_stubbed(capsys):
    assert cli.main(["apps", "sync"]) == 2
    assert "not implemented" in capsys.readouterr().err


def test_plan_defaults_to_recommended(system, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=("dolphin",)))
    assert cli.main(["plan", "kde"]) == 0
    out = capsys.readouterr().out
    assert "tier          recommended" in out
    assert "greetd (kept, never changed)" in out
    assert "snapper, config root (automatic)" in out


def test_plan_refuses_without_pacman(system, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(available=False))
    assert cli.main(["plan", "kde"]) == 1
    assert "pacman not found" in capsys.readouterr().err


def test_plan_reports_unresolved_packages_as_an_error(system, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(unknown=("nosuchpkg",)))
    assert cli.main(["plan", "kde", "--json"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "cannot resolve" in captured.err
    assert "nosuchpkg" in captured.err


def test_plan_surfaces_package_manager_errors(system, monkeypatch, capsys):
    class Broken:
        binary = "pacman"

        def is_available(self):
            return True

        def groups(self):
            return {}

        def installed(self, _packages):
            return frozenset()

        def resolve(self, _packages):
            raise PackageManagerError("database is locked")

    monkeypatch.setattr(cli, "_pacman", Broken)
    assert cli.main(["plan", "kde"]) == 1
    assert "database is locked" in capsys.readouterr().err


def test_plan_reports_installing_a_missing_display_manager(monkeypatch, capsys):
    bare = System(**{**SYSTEM.__dict__, "display_manager": None})
    monkeypatch.setattr(cli, "detect", lambda: bare)
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=("sddm",)))

    assert cli.main(["plan", "kde", "--tier", "core"]) == 0
    assert "would install and enable sddm" in capsys.readouterr().out


def test_plan_reports_a_foreign_display_manager_removed_by_expansion(monkeypatch, capsys):
    active = System(**{**SYSTEM.__dict__, "display_manager": "gdm"})
    monkeypatch.setattr(cli, "detect", lambda: active)
    monkeypatch.setattr(
        cli,
        "_pacman",
        lambda: FakePacman(
            groups={"plasma": ("plasma-desktop", "sddm-kcm")},
            resolved=("plasma-desktop",),
        ),
    )

    assert cli.main(["plan", "kde", "--tier", "full"]) == 0
    assert "excluded      sddm-kcm" in capsys.readouterr().out


def test_no_dm_keeps_a_desktop_profile_at_a_tty(monkeypatch, capsys):
    bare = System(**{**SYSTEM.__dict__, "display_manager": None})
    monkeypatch.setattr(cli, "detect", lambda: bare)
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=("plasma-desktop",)))

    assert cli.main(["plan", "kde", "--tier", "core", "--no-dm"]) == 0
    out = capsys.readouterr().out
    assert "no display manager would be enabled" in out
    assert "management disabled" in out


def test_install_dry_run_shows_argv_and_never_elevates(system, monkeypatch, no_elevation, capsys):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=("hyprland",)))
    assert cli.main(["install", "hyprland", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert no_elevation == []
    assert "would run (as root):" in out
    assert "pacman -S --needed --noconfirm --noprogressbar --color=never -- hyprland" in out
    assert "pkexec" in out
    assert "(plan on stdin)" in out


def test_install_noop_on_a_complete_profile_asks_for_no_password(
    system, monkeypatch, no_elevation, capsys
):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=()))
    state = State()
    state.put("hyprland", ProfileState(tier="core", status="complete", added=("hyprland",)))
    monkeypatch.setattr(cli, "_load_state", lambda: state)

    assert cli.main(["install", "hyprland", "--tier", "core"]) == 0
    assert no_elevation == []
    assert "already installed" in capsys.readouterr().out


def test_install_passes_the_plan_to_the_helper(system, monkeypatch, no_elevation):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=("hyprland", "fuzzel")))
    monkeypatch.setattr(cli, "_load_state", lambda: State())

    assert cli.main(["install", "hyprland", "--yes", "--no-snapshot"]) == 0
    verb, payload, extra = no_elevation[0]
    assert verb == "apply"
    assert payload["profile"] == "hyprland"
    assert payload["packages"] == ["hyprland", "fuzzel"]
    assert extra == ("--no-snapshot",)


def test_install_without_a_tty_and_without_yes_refuses(system, monkeypatch, no_elevation, capsys):
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(resolved=("hyprland",)))
    monkeypatch.setattr(cli, "_load_state", lambda: State())
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)

    assert cli.main(["install", "hyprland"]) == 1
    assert no_elevation == []
    assert "pass --yes" in capsys.readouterr().err


def test_remove_dry_run_lists_packages_and_orphans(system, monkeypatch, capsys):
    state = State()
    state.put("kde", ProfileState(tier="core", status="complete", added=("dolphin", "kate")))
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(orphans=("libkscreen",)))

    assert cli.main(["remove", "kde", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would remove  2 packages" in out
    assert "libkscreen" in out
    assert "pacman -Rns --noconfirm --noprogressbar --color=never -- dolphin kate" in out


def test_remove_refuses_a_profile_that_is_not_installed(system, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_state", lambda: State())
    assert cli.main(["remove", "kde", "--dry-run"]) == 1
    assert "not installed" in capsys.readouterr().err


def test_remove_keeps_packages_shared_with_another_profile(system, monkeypatch, capsys):
    state = State()
    state.put("kde", ProfileState(tier="core", status="complete", added=("dolphin", "kate")))
    state.put("gnome", ProfileState(tier="core", status="complete", added=("kate",)))
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman())

    assert cli.main(["remove", "kde", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would remove  1 packages" in out
    assert "kept" in out and "kate" in out


def test_status_reports_drift(system, monkeypatch, capsys):
    state = State()
    state.put(
        "hyprland",
        ProfileState(tier="core", status="complete", added=("hyprland", "fuzzel")),
    )
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_installed_packages", lambda _state: frozenset({"hyprland"}))

    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "hyprland" in out
    assert "missing since install: fuzzel" in out
