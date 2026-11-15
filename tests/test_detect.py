from pathlib import Path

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


def test_display_manager_symlink_is_resolved(tmp_path: Path, monkeypatch):
    unit = tmp_path / "gdm.service"
    unit.write_text("[Unit]\n")
    link = tmp_path / "display-manager.service"
    link.symlink_to(unit)
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", link)

    assert detect._display_manager() == "gdm"


def test_missing_display_manager_is_none(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(detect, "DISPLAY_MANAGER_UNIT", tmp_path / "nope.service")
    assert detect._display_manager() is None


def test_sessions_map_desktop_names_and_skip_malformed_files(tmp_path: Path, monkeypatch):
    (tmp_path / "kde.desktop").write_text("[Desktop Entry]\nDesktopNames=KDE;\n")
    (tmp_path / "both.desktop").write_text("[Desktop Entry]\nDesktopNames=GNOME;Unity;\n")
    (tmp_path / "unnamed.desktop").write_text("[Desktop Entry]\nName=No DesktopNames\n")
    (tmp_path / "broken.desktop").write_bytes(b"[Desktop Entry]\nDesktopNames=\xff\n")
    monkeypatch.setattr(detect, "SESSION_DIRS", (tmp_path,))

    sessions = detect._sessions()

    assert sessions["KDE"] == (str(tmp_path / "kde.desktop"),)
    assert sessions["GNOME"] == (str(tmp_path / "both.desktop"),)
    assert sessions["Unity"] == (str(tmp_path / "both.desktop"),)
    assert "No DesktopNames" not in sessions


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
