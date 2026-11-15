import stat
from pathlib import Path

from deswitch.core import probe


def test_write_creates_three_entries(tmp_path: Path):
    written = probe.write(tmp_path)
    assert len(written) == 3
    assert all(path.is_file() for path in written)
    assert sorted(path.name for path in written) == [
        "deswitch-probe-always.desktop",
        "deswitch-probe-gnome.desktop",
        "deswitch-probe-kde.desktop",
    ]


def test_only_show_in_tags(tmp_path: Path):
    probe.write(tmp_path)
    always = (tmp_path / "deswitch-probe-always.desktop").read_text()
    kde = (tmp_path / "deswitch-probe-kde.desktop").read_text()
    gnome = (tmp_path / "deswitch-probe-gnome.desktop").read_text()
    assert "OnlyShowIn" not in always
    assert "OnlyShowIn=KDE;" in kde
    assert "OnlyShowIn=GNOME;" in gnome
    assert "Exec=/bin/true" in always


def test_clean_removes_only_probe_files(tmp_path: Path):
    (tmp_path / "keep-me.desktop").write_text("[Desktop Entry]\nName=Keep\n")
    probe.write(tmp_path, refresh=lambda _directory: True)
    removed = probe.clean(tmp_path, refresh=lambda _directory: True)
    assert len(removed) == 3
    assert not list(tmp_path.glob("deswitch-probe-*"))
    assert (tmp_path / "keep-me.desktop").exists()


def test_clean_keeps_other_files_with_the_probe_prefix(tmp_path: Path):
    custom = tmp_path / "deswitch-probe-mine.desktop"
    custom.write_text("[Desktop Entry]\nName=Mine\n")
    probe.write(tmp_path, refresh=lambda _directory: True)

    removed = probe.clean(tmp_path, refresh=lambda _directory: True)

    assert len(removed) == 3
    assert custom.exists()


def test_write_refreshes_the_database_once(tmp_path: Path):
    calls: list[Path] = []
    probe.write(tmp_path, refresh=calls.append)
    assert calls == [tmp_path]


def test_write_sets_0644(tmp_path: Path):
    written = probe.write(tmp_path, refresh=lambda _directory: True)
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o644 for path in written)


def test_clean_on_missing_dir_is_noop(tmp_path: Path):
    assert probe.clean(tmp_path / "nope") == []


def test_write_is_idempotent(tmp_path: Path):
    probe.write(tmp_path)
    probe.write(tmp_path)
    assert len(list(tmp_path.glob("deswitch-probe-*.desktop"))) == 3
