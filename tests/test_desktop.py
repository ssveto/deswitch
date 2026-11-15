import os
import stat
from pathlib import Path

import pytest

from deswitch.core.desktop import (
    Entry,
    desktop_id,
    join_list,
    split_list,
    user_applications_dir,
)

SAMPLE = """\
[Desktop Entry]
Type=Application
Name=Dolphin
Categories=Qt;KDE;System;FileManager;
Exec=dolphin %u
Icon=system-file-manager

[Desktop Action new-window]
Name=New Window
Exec=dolphin
"""


def test_get_and_list_views():
    entry = Entry.from_text(SAMPLE)
    assert entry.get("Name") == "Dolphin"
    assert entry.name == "Dolphin"
    assert entry.categories == ["Qt", "KDE", "System", "FileManager"]
    assert entry.only_show_in == []
    assert entry.is_hidden is False


def test_set_existing_key_replaces_in_place():
    first = Entry.from_text(SAMPLE).set("OnlyShowIn", "KDE;")
    second = first.set("OnlyShowIn", "GNOME;")
    assert second.only_show_in == ["GNOME"]
    assert "OnlyShowIn=KDE;" not in second.lines
    assert second.lines.index("OnlyShowIn=GNOME;") == first.lines.index("OnlyShowIn=KDE;")
    assert len(second.lines) == len(first.lines)


def test_set_new_key_goes_at_end_of_target_group_only():
    entry = Entry.from_text(SAMPLE).set("OnlyShowIn", "KDE;")
    new_window = entry.lines.index("[Desktop Action new-window]")
    assert entry.lines.index("OnlyShowIn=KDE;") < new_window


def test_set_preserves_every_other_line_in_order():
    entry = Entry.from_text(SAMPLE)
    edited = entry.set("OnlyShowIn", "KDE;")
    remaining = [line for line in edited.lines if line != "OnlyShowIn=KDE;"]
    assert remaining == SAMPLE.splitlines()


def test_set_collapses_duplicate_keys():
    raw = (
        "[Desktop Entry]\n"
        "OnlyShowIn=KDE;\n"
        "Name=Dolphin\n"
        "OnlyShowIn=GNOME;\n"
    )
    entry = Entry.from_text(raw).set("OnlyShowIn", "KDE;")

    assert [line for line in entry.lines if line.startswith("OnlyShowIn=")] == [
        "OnlyShowIn=KDE;"
    ]
    assert entry.get("Name") == "Dolphin"
    assert entry.only_show_in == ["KDE"]


def test_set_localized_key_is_not_touched():
    entry = Entry.from_text("[Desktop Entry]\nName=Dolphin\nName[de]=Delfin\n")
    entry = entry.set("Name", "Dolphin2")
    assert entry.get("Name") == "Dolphin2"
    assert "Name[de]=Delfin" in entry.lines


def test_set_creates_missing_group():
    entry = Entry.from_text("[Desktop Entry]\nName=X\n").set("OnlyShowIn", "GNOME;", group="Extra")
    assert entry.lines[-2:] == ("[Extra]", "OnlyShowIn=GNOME;")


def test_unset_removes_only_the_key():
    entry = Entry.from_text(SAMPLE).set("OnlyShowIn", "KDE;").unset("OnlyShowIn")
    assert entry.only_show_in == []
    assert entry.lines == tuple(SAMPLE.splitlines())


def test_round_trip_text():
    entry = Entry.from_text(SAMPLE)
    assert entry.text() == SAMPLE


def test_write_creates_parents(tmp_path: Path):
    target = tmp_path / "a" / "b" / "x.desktop"
    Entry.from_text(SAMPLE).write(target)
    assert Entry.read(target).get("Name") == "Dolphin"


def test_hidden_flags():
    assert Entry.from_text("[Desktop Entry]\nHidden=true\n").is_hidden
    assert Entry.from_text("[Desktop Entry]\nNoDisplay=True\n").is_hidden
    assert not Entry.from_text("[Desktop Entry]\nNoDisplay=false\n").is_hidden


def test_count_sees_duplicates_and_ignores_localized_keys():
    entry = Entry.from_text(
        "[Desktop Entry]\n"
        "OnlyShowIn=KDE;\n"
        "OnlyShowIn=GNOME;\n"
        "OnlyShowIn[de]=KDE;\n"
        "\n"
        "[Desktop Action new-window]\n"
        "OnlyShowIn=GNOME;\n"
    )
    assert entry.count("OnlyShowIn") == 2
    assert entry.count("NotShowIn") == 0
    assert entry.count("OnlyShowIn", group="Desktop Action new-window") == 1


def test_desktop_id_relative_to_data_dir(tmp_path: Path):
    data = tmp_path / "usr/share"
    nested = data / "applications" / "kde4" / "dolphin.desktop"
    nested.parent.mkdir(parents=True)
    nested.write_text(SAMPLE)
    assert desktop_id(nested, (data,)) == "kde4-dolphin.desktop"
    assert desktop_id(nested / ".." / ".." / ".." / "x.desktop", (data,)) == "x.desktop"


def test_list_helpers():
    assert join_list(["KDE"]) == "KDE;"
    assert join_list(["KDE", "GNOME"]) == "KDE;GNOME;"
    assert split_list("KDE;GNOME;") == ["KDE", "GNOME"]
    assert split_list(None) == []


def test_user_applications_dir_honours_xdg(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert user_applications_dir() == tmp_path / "applications"


def test_relative_xdg_data_home_is_ignored(monkeypatch):
    home = Path.home()
    for value in ("relative/path", "~/.local/share", ""):
        monkeypatch.setenv("XDG_DATA_HOME", value)
        assert user_applications_dir() == home / ".local" / "share" / "applications"


def test_crlf_is_preserved_and_new_keys_use_crlf():
    raw = "[Desktop Entry]\r\nName=Dolphin\r\nExec=dolphin %u\r\n"
    entry = Entry.from_text(raw)
    assert entry.text() == raw

    edited = entry.set("OnlyShowIn", "KDE;")
    assert edited.text() == raw + "OnlyShowIn=KDE;\r\n"
    assert edited.unset("OnlyShowIn").text() == raw


def test_read_and_write_preserve_crlf_bytes(tmp_path: Path):
    raw = "[Desktop Entry]\r\nName=Dolphin\r\nExec=dolphin %u\r\n"
    target = tmp_path / "x.desktop"
    target.write_bytes(raw.encode())
    entry = Entry.read(target)
    assert entry.text() == raw
    entry.write(target)
    assert target.read_bytes() == raw.encode()


def test_missing_final_newline_is_preserved():
    raw = "[Desktop Entry]\nName=Y"
    entry = Entry.from_text(raw)
    assert entry.text() == raw

    edited = entry.set("OnlyShowIn", "KDE;")
    assert edited.text() == raw + "\nOnlyShowIn=KDE;\n"
    # Removing the added key leaves the separator newline that was needed to
    # append it; every other byte is unchanged.
    assert edited.unset("OnlyShowIn").text() == raw + "\n"


def test_bom_is_preserved_and_does_not_create_a_second_group():
    raw = "\ufeff[Desktop Entry]\nName=Z\n"
    entry = Entry.from_text(raw)
    assert entry.get("Name") == "Z"
    assert entry.lines[0] == "[Desktop Entry]"

    edited = entry.set("OnlyShowIn", "KDE;")
    assert edited.text().startswith("\ufeff[Desktop Entry]\n")
    assert edited.text().count("[Desktop Entry]") == 1
    assert edited.only_show_in == ["KDE"]
    assert edited.unset("OnlyShowIn").text() == raw


def test_write_is_atomic_and_leaves_the_original_on_failure(tmp_path: Path, monkeypatch):
    target = tmp_path / "x.desktop"
    target.write_text("original")

    def boom(*_args):
        raise OSError("boom")

    monkeypatch.setattr("deswitch.core.fs.os.replace", boom)

    with pytest.raises(OSError, match="boom"):
        Entry.from_text("[Desktop Entry]\nName=X\n").write(target)

    assert target.read_text() == "original"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["x.desktop"]


def test_write_replaces_a_symlink_instead_of_following_it(tmp_path: Path):
    sentinel = tmp_path / "sentinel"
    sentinel.write_text("do not touch")
    target = tmp_path / "x.desktop"
    target.symlink_to(sentinel)

    Entry.from_text("[Desktop Entry]\nName=X\n").write(target)

    assert not target.is_symlink()
    assert sentinel.read_text() == "do not touch"
    assert Entry.read(target).get("Name") == "X"


def test_write_sets_0644_regardless_of_umask(tmp_path: Path):
    target = tmp_path / "x.desktop"
    old = os.umask(0o077)
    try:
        Entry.from_text("[Desktop Entry]\nName=X\n").write(target)
    finally:
        os.umask(old)
    assert stat.S_IMODE(target.stat().st_mode) == 0o644


def test_desktop_id_does_not_resolve_a_symlinked_entry(tmp_path: Path):
    data = tmp_path / "data"
    nested = data / "applications" / "sub"
    nested.mkdir(parents=True)
    real = tmp_path / "real.desktop"
    real.write_text(SAMPLE)
    link = nested / "foo.desktop"
    link.symlink_to(real)

    assert desktop_id(link, (data,)) == "sub-foo.desktop"
