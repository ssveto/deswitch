import json
import os
from pathlib import Path

import pytest

from deswitch import cli
from deswitch.core.detect import System
from deswitch.core.pkg.base import PackageManagerError
from deswitch.helper.state import ProfileState, State
from fakes import FakePacman

DOLPHIN = "org.kde.dolphin.desktop"
ARK = "org.kde.ark.desktop"
FIREFOX = "firefox.desktop"


def desktop_entry(name: str, extra: str = "") -> str:
    return f"[Desktop Entry]\nType=Application\nName={name}\nExec=true\n{extra}"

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
    assert "polkit agent" in out


def test_render_maps_events_and_surfaces_unparseable_lines(capsys):
    cli._render('{"event": "phase", "name": "install", "state": "start", "total": 2}')
    cli._render('{"event": "pkg", "name": "dolphin", "current": 1, "total": 2}')
    cli._render('{"event": "phase", "name": "snapshot", "state": "ok", "id": "84"}')
    cli._render("warning: a plain line from pacman")
    cli._render('{"mystery": true}')
    cli._render("")
    captured = capsys.readouterr()

    assert "[install] start" in captured.out
    assert "[1/2] dolphin" in captured.out
    assert "[snapshot] ok (id 84)" in captured.out
    assert "warning: a plain line from pacman" in captured.out
    assert '{"mystery": true}' in captured.out


def test_unknown_profile_exits_1(capsys, system):
    assert cli.main(["plan", "xfce"]) == 1
    assert "unknown profile" in capsys.readouterr().err


@pytest.fixture
def app_tree(tmp_path, monkeypatch):
    data = tmp_path / "share"
    applications = data / "applications"
    applications.mkdir(parents=True)
    (applications / DOLPHIN).write_text(desktop_entry("Dolphin"))
    (applications / ARK).write_text(desktop_entry("Ark", "OnlyShowIn=KDE;\n"))
    (applications / FIREFOX).write_text(desktop_entry("Firefox"))

    monkeypatch.setattr(cli.apps_mod, "xdg_data_dirs", lambda: (data,))
    state = State()
    state.put(
        "kde",
        ProfileState(tier="core", status="complete", added=("plasma-desktop",)),
    )
    monkeypatch.setattr(cli, "_state_for_apps", lambda: state)
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman())
    return data


def data_home() -> Path:
    return Path(os.environ["XDG_DATA_HOME"])


def config_home() -> Path:
    return Path(os.environ["XDG_CONFIG_HOME"])


def test_apps_sync_writes_overrides_and_mime_defaults(app_tree, no_elevation, capsys):
    assert cli.main(["apps", "sync"]) == 0
    out = capsys.readouterr().out

    assert no_elevation == []
    assert "2 written" in out
    assert "1 skipped" in out
    written = data_home() / "applications" / DOLPHIN
    assert "OnlyShowIn=KDE;" in written.read_text()
    assert (config_home() / "kde-mimeapps.list").exists()
    assert not (data_home() / "applications" / FIREFOX).exists()


def test_apps_sync_is_idempotent(app_tree, capsys):
    assert cli.main(["apps", "sync"]) == 0
    capsys.readouterr()
    assert cli.main(["apps", "sync"]) == 0
    out = capsys.readouterr().out
    assert "0 written" in out
    assert "0 conflicts" in out


def test_apps_sync_dry_run_writes_nothing(app_tree, capsys):
    assert cli.main(["apps", "sync", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "2 written" in out
    assert "dry run" in out
    assert not (data_home() / "applications" / DOLPHIN).exists()
    assert not (config_home() / "kde-mimeapps.list").exists()


def test_apps_sync_reports_a_conflict_and_exits_1(app_tree, capsys):
    target = data_home() / "applications" / DOLPHIN
    target.parent.mkdir(parents=True)
    target.write_text("user file\n")

    assert cli.main(["apps", "sync"]) == 1
    captured = capsys.readouterr()
    assert "1 conflicts" in captured.out
    assert "not managed by deswitch" in captured.out
    assert target.read_text() == "user file\n"


def test_apps_sync_json_shape(app_tree, capsys):
    assert cli.main(["apps", "sync", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)

    assert payload["dry_run"] is False
    assert payload["counts"] == {"write": 2, "remove": 0, "skip": 1, "conflict": 0}
    kinds = {change["kind"] for change in payload["changes"]}
    assert kinds == {"override", "mime"}


def test_apps_without_a_subcommand_is_a_usage_error(capsys):
    assert cli.main(["apps"]) == 2
    assert "specify" in capsys.readouterr().err


def test_apps_sync_refuses_a_corrupt_manifest(app_tree, capsys):
    manifest = Path(os.environ["XDG_STATE_HOME"]) / "deswitch" / "overrides.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{not json")

    assert cli.main(["apps", "sync"]) == 1
    assert "overrides.json" in capsys.readouterr().err
    assert manifest.read_text() == "{not json"


def test_apps_undo_refuses_a_corrupt_manifest(app_tree, capsys):
    manifest = Path(os.environ["XDG_STATE_HOME"]) / "deswitch" / "overrides.json"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("[]")

    assert cli.main(["apps", "undo"]) == 1
    assert "overrides.json" in capsys.readouterr().err


def test_apps_undo_removes_written_files(app_tree, capsys):
    assert cli.main(["apps", "sync"]) == 0
    capsys.readouterr()

    assert cli.main(["apps", "undo"]) == 0
    out = capsys.readouterr().out
    assert "2 removed" in out
    assert not (data_home() / "applications" / DOLPHIN).exists()
    assert not (config_home() / "kde-mimeapps.list").exists()


def test_apps_undo_refuses_an_edited_target_without_force(app_tree, capsys):
    assert cli.main(["apps", "sync"]) == 0
    target = data_home() / "applications" / DOLPHIN
    target.write_text("edited\n")
    capsys.readouterr()

    assert cli.main(["apps", "undo"]) == 1
    assert "1 conflicts" in capsys.readouterr().out
    assert target.read_text() == "edited\n"

    assert cli.main(["apps", "undo", "--force"]) == 0
    assert not target.exists()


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


def test_remove_json_is_a_preview_that_never_elevates(
    system, monkeypatch, no_elevation, capsys
):
    state = State()
    state.put("kde", ProfileState(tier="core", status="complete", added=("dolphin", "kate")))
    state.put("gnome", ProfileState(tier="core", status="complete", added=("kate",)))
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_pacman", lambda: FakePacman(orphans=("libkscreen",)))

    assert cli.main(["remove", "kde", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["profile"] == "kde"
    assert payload["tier"] == "core"
    assert payload["status"] == "complete"
    assert payload["packages"] == ["dolphin"]
    assert payload["shared"] == ["kate"]
    assert payload["orphans"] == ["libkscreen"]
    assert no_elevation == []


def test_status_json_reports_every_bundled_profile(system, monkeypatch, capsys):
    state = State()
    state.put(
        "hyprland",
        ProfileState(tier="core", status="complete", added=("hyprland", "fuzzel")),
    )
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_installed_packages", lambda _state: frozenset({"hyprland"}))

    assert cli.main(["status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    rows = {row["id"]: row for row in payload["profiles"]}
    assert set(rows) == {"gnome", "hyprland", "kde", "niri"}
    assert rows["hyprland"]["installed"] is True
    assert rows["hyprland"]["status"] == "complete"
    assert rows["hyprland"]["tier"] == "core"
    assert rows["hyprland"]["drift"] == ["fuzzel"]
    assert rows["hyprland"]["session"] is True
    assert rows["kde"]["installed"] is False
    assert "status" not in rows["kde"]


def test_apps_undo_json_shape(app_tree, capsys):
    assert cli.main(["apps", "sync"]) == 0
    capsys.readouterr()

    assert cli.main(["apps", "undo", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["remove"] == 2
    assert payload["counts"]["conflict"] == 0
    assert {change["action"] for change in payload["changes"]} == {"remove"}


def test_status_does_not_report_drift_for_a_removed_profile(system, monkeypatch, capsys):
    state = State()
    state.put(
        "kde",
        ProfileState(tier="core", status="removed", added=("dolphin", "kate")),
    )
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_installed_packages", lambda _state: frozenset())

    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "kde        removed      core" in out
    assert "missing since install" not in out


def test_status_json_has_no_drift_for_a_removed_profile(system, monkeypatch, capsys):
    state = State()
    state.put(
        "kde",
        ProfileState(tier="core", status="removed", added=("dolphin", "kate")),
    )
    monkeypatch.setattr(cli, "_load_state", lambda: state)
    monkeypatch.setattr(cli, "_installed_packages", lambda _state: frozenset())

    assert cli.main(["status", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    kde = next(row for row in payload["profiles"] if row["id"] == "kde")
    assert kde["status"] == "removed"
    assert kde["drift"] == []
