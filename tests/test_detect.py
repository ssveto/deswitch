from pathlib import Path

import pytest

from deswitch.core import detect


def test_os_release_parses_quotes_comments_and_id_like(tmp_path: Path, monkeypatch):
    path = tmp_path / "os-release"
    path.write_text(
        "# comment\n"
        "ID=endeavouros\n"
        'ID_LIKE="arch rhel"\n'
        'NAME="EndeavourOS"\n'
        "EMPTY=\n"
    )
    monkeypatch.setattr(detect, "OS_RELEASE", path)

    values = detect._os_release()

    assert values["ID"] == "endeavouros"
    assert values["ID_LIKE"] == "arch rhel"
    assert values["NAME"] == "EndeavourOS"
    assert values["EMPTY"] == ""


def test_os_release_missing_file_is_empty(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(detect, "OS_RELEASE", tmp_path / "nope")
    assert detect._os_release() == {}


def test_root_filesystem_is_read_from_mounts(tmp_path: Path, monkeypatch):
    mounts = tmp_path / "mounts"
    mounts.write_text(
        "proc /proc proc rw 0 0\n"
        "overlay / overlay rw 0 0\n"
        "/dev/nvme0n1p2 / btrfs rw,subvol=/@ 0 0\n"
    )
    monkeypatch.setattr(detect, "MOUNTS", mounts)
    assert detect._root_fs() == "overlay"


def test_root_filesystem_missing_mounts_is_unknown(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(detect, "MOUNTS", tmp_path / "nope")
    assert detect._root_fs() is None


# -- display manager -------------------------------------------------------


def test_display_manager_symlink_is_resolved(tmp_path: Path, monkeypatch):
    unit = tmp_path / "gdm.service"
    unit.write_text("[Unit]\n")
    link = tmp_path / "display-manager.service"
    link.symlink_to(unit)
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", link)

    assert detect._display_manager() == ("gdm", False)


def test_missing_display_manager_is_none(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", tmp_path / "nope.service")
    assert detect._display_manager() == (None, False)


def test_broken_display_manager_symlink_is_reported(tmp_path: Path, monkeypatch):
    link = tmp_path / "display-manager.service"
    link.symlink_to(tmp_path / "gone" / "sddm.service")
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", link)

    assert detect._display_manager() == ("sddm", True)


def test_a_regular_display_manager_unit_is_read_for_its_executable(tmp_path: Path, monkeypatch):
    unit = tmp_path / "display-manager.service"
    unit.write_text(
        "[Service]\n"
        "ExecStart=/usr/bin/sddm --no-daemon\n"
    )
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", unit)

    assert detect._display_manager() == ("sddm", False)


def test_a_regular_unit_without_exec_start_is_unknown(tmp_path: Path, monkeypatch):
    unit = tmp_path / "display-manager.service"
    unit.write_text("[Unit]\nDescription=whatever\n")
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", unit)

    assert detect._display_manager() == (None, False)


def test_an_unreadable_regular_unit_is_unknown(tmp_path: Path, monkeypatch):
    unit = tmp_path / "display-manager.service"
    unit.write_bytes(b"\xff\xfe")
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", unit)
    assert detect._display_manager() == (None, False)


# -- sessions --------------------------------------------------------------


@pytest.fixture
def session_env(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(detect, "DEFAULT_DATA_DIRS", ())
    data = tmp_path / "share"
    wayland = data / "wayland-sessions"
    x11 = data / "xsessions"
    wayland.mkdir(parents=True)
    x11.mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_DIRS", str(data))
    return wayland, x11


def test_session_dirs_come_from_xdg_data_dirs_plus_fixed_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "DEFAULT_DATA_DIRS", (Path("/usr/share"),))
    monkeypatch.setenv("XDG_DATA_DIRS", f"{tmp_path}/share:relative/path")
    dirs = detect.session_dirs()

    assert dirs[0] == tmp_path / "share" / "wayland-sessions"
    assert Path("/usr/share/wayland-sessions") in dirs
    assert Path("/usr/share/xsessions") in dirs
    assert not any("relative" in str(path) for path in dirs)
    assert len(dirs) == len(set(dirs))


def test_sessions_map_desktop_names(session_env):
    wayland, _ = session_env
    (wayland / "kde.desktop").write_text("[Desktop Entry]\nDesktopNames=KDE;\n")
    (wayland / "both.desktop").write_text("[Desktop Entry]\nDesktopNames=GNOME;Unity;\n")

    sessions, unidentified = detect._sessions()

    assert sessions["KDE"] == (str(wayland / "kde.desktop"),)
    assert sessions["GNOME"] == (str(wayland / "both.desktop"),)
    assert sessions["Unity"] == (str(wayland / "both.desktop"),)
    assert unidentified == ()


def test_a_session_without_desktop_names_falls_back_to_the_stem(session_env):
    wayland, _ = session_env
    path = wayland / "sway.desktop"
    path.write_text("[Desktop Entry]\nName=Sway\n")

    sessions, unidentified = detect._sessions()

    assert sessions["sway"] == (str(path),)
    assert unidentified == (str(path),)


def test_xdg_only_sessions_are_found(session_env):
    _, x11 = session_env
    path = x11 / "xfce.desktop"
    path.write_text("[Desktop Entry]\nDesktopNames=XFCE;\n")

    sessions, _ = detect._sessions()
    assert sessions["XFCE"] == (str(path),)


def test_malformed_session_files_are_ignored(session_env, monkeypatch):
    wayland, _ = session_env
    bad = wayland / "broken.desktop"
    bad.write_bytes(b"[Desktop Entry]\nDesktopNames=\xff\n")
    denied = wayland / "denied.desktop"
    denied.write_text("[Desktop Entry]\nDesktopNames=DENIED;\n")
    real_read = detect.Entry.read

    def guarded(path):
        if Path(path) == denied:
            raise PermissionError(path)
        return real_read(path)

    monkeypatch.setattr(detect.Entry, "read", staticmethod(guarded))

    sessions, unidentified = detect._sessions()
    assert sessions == {}
    assert unidentified == ()


def test_missing_session_dirs_are_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "DEFAULT_DATA_DIRS", ())
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "nowhere"))
    assert detect._sessions() == ({}, ())


# -- polkit and desktop variable -------------------------------------------


@pytest.fixture
def no_polkit(monkeypatch, tmp_path):
    monkeypatch.setattr(detect.shutil, "which", lambda _name: None)
    monkeypatch.setattr(detect, "POLKIT_AGENT_LIB_DIRS", ())
    monkeypatch.setattr(detect, "AUTOSTART_DIRS", ())


def test_polkit_agent_is_found_on_path(monkeypatch, no_polkit):
    monkeypatch.setattr(
        detect.shutil,
        "which",
        lambda name: "/usr/bin/hyprpolkitagent" if name == "hyprpolkitagent" else None,
    )
    assert detect._polkit_agent() == "hyprpolkitagent"


def test_polkit_agent_is_found_in_the_lib_directory(tmp_path, monkeypatch, no_polkit):
    (tmp_path / "polkit-kde-authentication-agent-1").touch()
    monkeypatch.setattr(detect, "POLKIT_AGENT_LIB_DIRS", (tmp_path,))
    assert detect._polkit_agent() == "polkit-kde-authentication-agent-1"


def test_polkit_agent_is_found_in_autostart(tmp_path, monkeypatch, no_polkit):
    directory = tmp_path / "autostart"
    directory.mkdir()
    (directory / "polkit-gnome-authentication-agent-1.desktop").write_text("[Desktop Entry]\n")
    monkeypatch.setattr(detect, "AUTOSTART_DIRS", (directory,))
    assert detect._polkit_agent() == "polkit-gnome-authentication-agent-1"


def test_no_polkit_agent_is_none(no_polkit):
    assert detect._polkit_agent() is None


def test_current_desktop_falls_back_to_session_variables(monkeypatch):
    for variable in ("XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP", "DESKTOP_SESSION"):
        monkeypatch.delenv(variable, raising=False)

    assert detect._current_desktop() == ""

    monkeypatch.setenv("DESKTOP_SESSION", "plasma")
    assert detect._current_desktop() == "plasma"

    monkeypatch.setenv("XDG_SESSION_DESKTOP", "GNOME")
    assert detect._current_desktop() == "GNOME"

    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert detect._current_desktop() == "KDE"


# -- misc ------------------------------------------------------------------


def test_present_uses_the_lookup(monkeypatch):
    monkeypatch.setattr(
        "deswitch.core.detect.shutil.which",
        lambda name: "/usr/bin/x" if name in ("fuzzel", "waybar") else None,
    )
    assert detect._present(("fuzzel", "waybar", "rofi")) == ("fuzzel", "waybar")


def test_has_session_is_exact():
    system = detect.System(
        os_id="arch",
        family=("arch",),
        display_manager=None,
        sessions={"KDE": ("/usr/share/wayland-sessions/plasma.desktop",)},
        launchers=(),
        root_fs="btrfs",
        snapshot_tools=(),
        current_desktop="KDE",
    )
    assert system.has_session("KDE")
    assert not system.has_session("kde")
    assert system.is_arch_family


def test_os_name_prefers_pretty_name_then_name_then_id():
    assert detect._os_name({"PRETTY_NAME": "EndeavourOS", "NAME": "x"}, "endeavouros") == "EndeavourOS"  # noqa: E501
    assert detect._os_name({"NAME": "Arch Linux"}, "arch") == "Arch Linux"
    assert detect._os_name({}, "arch") == "arch"


def test_identity_fields_are_strings():
    assert isinstance(detect._user(), str)
    assert isinstance(detect._host(), str)
    assert isinstance(detect._kernel(), str)
