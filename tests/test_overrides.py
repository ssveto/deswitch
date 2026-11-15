from __future__ import annotations

import json
import os
import stat
from datetime import UTC, datetime
from pathlib import Path

import pytest

from deswitch.core import apps, overrides
from deswitch.core.overrides import (
    CONFLICT,
    MIME,
    OVERRIDE,
    REMOVE,
    SKIP,
    WRITE,
    Change,
    Manifest,
    MimeRecord,
    OverrideError,
    OverrideRecord,
)
from deswitch.core.profiles import load_all

NOW = datetime(2026, 11, 15, 20, 0, tzinfo=UTC)
STAMP = "2026-11-15T20:00:00Z"

SOURCE = """\
[Desktop Entry]
Type=Application
Name={name}
Exec=true
"""


def source_index(tmp_path: Path, name: str = "org.kde.dolphin.desktop", text: str | None = None):
    data = tmp_path / "share"
    path = data / "applications" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text if text is not None else SOURCE.format(name="Dolphin"))
    return apps.build_index((data,))


def run_sync(
    index,
    ownership,
    *,
    manifest: Manifest,
    applications_dir: Path,
    dry_run: bool = False,
):
    return overrides.sync_overrides(
        index,
        ownership,
        manifest=manifest,
        applications_dir=applications_dir,
        dry_run=dry_run,
        stamp=STAMP,
    )


def target(tmp_path: Path, name: str = "org.kde.dolphin.desktop") -> Path:
    return tmp_path / "apps" / name


# -- overrides -------------------------------------------------------------


def test_first_sync_writes_an_override_and_records_it(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")

    changes, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )

    assert [change.action for change in changes] == [WRITE]
    written = target(tmp_path)
    assert written.read_text() == SOURCE.format(name="Dolphin") + "OnlyShowIn=KDE;\n"
    record = records["org.kde.dolphin.desktop"]
    assert record.tokens == ("KDE",)
    assert record.target == str(written)
    assert record.source == str(index["org.kde.dolphin.desktop"])
    assert record.written_at == STAMP


def test_second_sync_is_a_no_op(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    ownership = {"org.kde.dolphin.desktop": ("KDE",)}
    _, records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )
    manifest.overrides = records

    changes, records_again = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )

    assert changes == []
    assert records_again == records


def test_source_update_is_rewritten_and_the_hash_changes(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    ownership = {"org.kde.dolphin.desktop": ("KDE",)}
    _, records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )
    manifest.overrides = records

    source = index["org.kde.dolphin.desktop"]
    source.write_text(SOURCE.format(name="Dolphin 2"))
    changes, new_records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )

    assert [change.action for change in changes] == [WRITE]
    assert "Name=Dolphin 2" in target(tmp_path).read_text()
    assert new_records["org.kde.dolphin.desktop"].source_sha256 != records[
        "org.kde.dolphin.desktop"
    ].source_sha256


def test_source_deletion_removes_our_target_and_manifest_entry(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    _, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )
    manifest.overrides = records
    index["org.kde.dolphin.desktop"].unlink()

    changes, new_records = run_sync(
        {}, {}, manifest=manifest, applications_dir=tmp_path / "apps"
    )

    assert [change.action for change in changes] == [REMOVE]
    assert not target(tmp_path).exists()
    assert new_records == {}


def test_source_gaining_not_show_in_drops_our_override(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    ownership = {"org.kde.dolphin.desktop": ("KDE",)}
    _, records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )
    manifest.overrides = records

    index["org.kde.dolphin.desktop"].write_text(
        SOURCE.format(name="Dolphin") + "NotShowIn=KDE;\n"
    )
    changes, new_records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )

    assert [change.action for change in changes] == [REMOVE]
    assert "NotShowIn" in changes[0].reason
    assert not target(tmp_path).exists()
    assert new_records == {}


def test_source_directive_contradicting_ownership_is_a_skip(tmp_path: Path):
    index = source_index(
        tmp_path, text=SOURCE.format(name="Dolphin") + "NotShowIn=KDE;\n"
    )
    manifest = Manifest(path=tmp_path / "manifest.json")

    changes, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )

    assert [change.action for change in changes] == [SKIP]
    assert "packager NotShowIn excludes KDE" in changes[0].reason
    assert records == {}
    assert not target(tmp_path).exists()


def test_source_already_controlling_visibility_is_reported_as_a_skip(tmp_path: Path):
    index = source_index(
        tmp_path, text=SOURCE.format(name="Dolphin") + "OnlyShowIn=KDE;\n"
    )
    manifest = Manifest(path=tmp_path / "manifest.json")

    changes, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )

    assert [change.action for change in changes] == [apps.SKIP]
    assert str(index["org.kde.dolphin.desktop"]) in changes[0].reason
    assert records == {}
    assert not target(tmp_path).exists()


def test_an_unmanaged_target_is_a_conflict_and_is_never_overwritten(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    existing = target(tmp_path)
    existing.parent.mkdir(parents=True)
    existing.write_text("user file\n")

    changes, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )

    assert [change.action for change in changes] == [CONFLICT]
    assert existing.read_text() == "user file\n"
    assert records == {}


@pytest.mark.parametrize(
    "payload",
    [
        "{not json",
        json.dumps([]),
        json.dumps({"version": 99, "overrides": {}}),
        json.dumps({"version": 1, "overrides": {"x.desktop": {"source": "s"}}}),
        json.dumps({"version": 1, "overrides": {}, "mimeapps": []}),
    ],
)
def test_a_corrupt_or_unknown_manifest_refuses_to_load(tmp_path: Path, payload: str):
    path = tmp_path / "manifest.json"
    path.write_text(payload)
    with pytest.raises(OverrideError, match="manifest.json"):
        Manifest.read(path)


def test_missing_manifest_is_empty(tmp_path: Path):
    manifest = Manifest.read(tmp_path / "manifest.json")
    assert manifest.overrides == {}
    assert manifest.mimeapps == {}


def test_manifest_round_trip_and_mode(tmp_path: Path):
    path = tmp_path / "state" / "overrides.json"
    manifest = Manifest(
        path=path,
        overrides={
            "a.desktop": OverrideRecord(
                source="/usr/share/applications/a.desktop",
                source_sha256="a" * 64,
                target="/home/u/.local/share/applications/a.desktop",
                target_sha256="b" * 64,
                tokens=("KDE",),
                written_at=STAMP,
            )
        },
        mimeapps={
            "kde-mimeapps.list": MimeRecord(
                path="/home/u/.config/kde-mimeapps.list",
                sha256="c" * 64,
                profile="kde",
                written_at=STAMP,
            )
        },
    )
    manifest.write()

    restored = Manifest.read(path)
    assert restored.overrides == manifest.overrides
    assert restored.mimeapps == manifest.mimeapps
    assert json.loads(path.read_text())["version"] == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_dry_run_changes_nothing(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")

    changes, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
        dry_run=True,
    )

    assert [change.action for change in changes] == [WRITE]
    assert not target(tmp_path).exists()
    assert not (tmp_path / "apps").exists()
    assert records  # planned record, but never persisted


def test_a_failed_atomic_write_leaves_no_partial_file(tmp_path: Path, monkeypatch):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")

    def boom(*_args):
        raise OSError("boom")

    monkeypatch.setattr("deswitch.core.fs.os.replace", boom)
    with pytest.raises(OSError, match="boom"):
        run_sync(
            index,
            {"org.kde.dolphin.desktop": ("KDE",)},
            manifest=manifest,
            applications_dir=tmp_path / "apps",
        )

    applications = tmp_path / "apps"
    assert not target(tmp_path).exists()
    assert list(applications.iterdir()) == []


def test_a_managed_symlinked_target_is_replaced_not_followed(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    ownership = {"org.kde.dolphin.desktop": ("KDE",)}
    _, records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )
    manifest.overrides = records

    written = target(tmp_path)
    sentinel = tmp_path / "sentinel.desktop"
    written.rename(sentinel)
    written.symlink_to(sentinel)

    source = index["org.kde.dolphin.desktop"]
    source.write_text(SOURCE.format(name="Dolphin 2"))
    changes, _ = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )

    assert [change.action for change in changes] == [WRITE]
    assert not written.is_symlink()
    assert "Dolphin 2" in written.read_text()
    assert sentinel.read_text() == SOURCE.format(name="Dolphin") + "OnlyShowIn=KDE;\n"


def test_an_edited_managed_target_is_a_conflict(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    ownership = {"org.kde.dolphin.desktop": ("KDE",)}
    _, records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )
    manifest.overrides = records
    written = target(tmp_path)
    written.write_text("edited by user\n")

    source = index["org.kde.dolphin.desktop"]
    source.write_text(SOURCE.format(name="Dolphin 2"))
    changes, new_records = run_sync(
        index, ownership, manifest=manifest, applications_dir=tmp_path / "apps"
    )

    assert [change.action for change in changes] == [CONFLICT]
    assert written.read_text() == "edited by user\n"
    assert "org.kde.dolphin.desktop" in new_records


def test_ownership_change_rewrites_the_tokens(tmp_path: Path):
    index = source_index(tmp_path)
    manifest = Manifest(path=tmp_path / "manifest.json")
    _, records = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("KDE",)},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )
    manifest.overrides = records

    changes, _ = run_sync(
        index,
        {"org.kde.dolphin.desktop": ("GNOME", "KDE")},
        manifest=manifest,
        applications_dir=tmp_path / "apps",
    )

    assert [change.action for change in changes] == [WRITE]
    assert "OnlyShowIn=GNOME;KDE;" in target(tmp_path).read_text()


# -- MIME defaults ---------------------------------------------------------


def run_mime(profiles, installed, *, manifest, config_home, dry_run: bool = False):
    return overrides.sync_mime(
        profiles,
        installed=installed,
        manifest=manifest,
        config_home=config_home,
        dry_run=dry_run,
        stamp=STAMP,
    )


KDE_MIME = """\
[Default Applications]
application/pdf=org.kde.okular.desktop
image/jpeg=org.kde.gwenview.desktop
image/png=org.kde.gwenview.desktop
inode/directory=org.kde.dolphin.desktop
text/plain=org.kde.kate.desktop
"""


def test_mime_defaults_are_written_for_an_installed_profile(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    changes, records = run_mime(
        load_all(), {"kde"}, manifest=manifest, config_home=tmp_path / "config"
    )

    assert [change.action for change in changes] == [WRITE]
    written = tmp_path / "config" / "kde-mimeapps.list"
    assert written.read_text() == KDE_MIME
    assert records["kde-mimeapps.list"].profile == "kde"
    assert stat.S_IMODE(written.stat().st_mode) == 0o644


def test_mime_defaults_are_idempotent(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    _, records = run_mime(
        load_all(), {"kde"}, manifest=manifest, config_home=tmp_path / "config"
    )
    manifest.mimeapps = records

    changes, again = run_mime(
        load_all(), {"kde"}, manifest=manifest, config_home=tmp_path / "config"
    )
    assert changes == []
    assert again == records


def test_a_profile_without_defaults_produces_no_file(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    changes, records = run_mime(
        load_all(), {"hyprland"}, manifest=manifest, config_home=tmp_path / "config"
    )
    assert changes == []
    assert records == {}
    assert not (tmp_path / "config").exists()


def test_removing_a_profile_removes_its_mime_file(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    _, records = run_mime(
        load_all(), {"kde"}, manifest=manifest, config_home=tmp_path / "config"
    )
    manifest.mimeapps = records

    changes, again = run_mime(
        load_all(), {"gnome"}, manifest=manifest, config_home=tmp_path / "config"
    )

    assert sorted(change.action for change in changes) == [REMOVE, WRITE]
    assert not (tmp_path / "config" / "kde-mimeapps.list").exists()
    assert (tmp_path / "config" / "gnome-mimeapps.list").exists()
    assert set(again) == {"gnome-mimeapps.list"}


def test_a_user_mime_file_is_never_clobbered(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    config = tmp_path / "config"
    config.mkdir()
    existing = config / "kde-mimeapps.list"
    existing.write_text("[Default Applications]\n")

    changes, records = run_mime(load_all(), {"kde"}, manifest=manifest, config_home=config)

    assert [change.action for change in changes] == [CONFLICT]
    assert existing.read_text() == "[Default Applications]\n"
    assert records == {}


def test_global_mimeapps_list_is_never_written(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    run_mime(load_all(), {"kde", "gnome"}, manifest=manifest, config_home=tmp_path / "config")
    assert not (tmp_path / "config" / "mimeapps.list").exists()


def test_mime_deps_dry_run_keeps_the_tree_clean(tmp_path: Path):
    manifest = Manifest(path=tmp_path / "manifest.json")
    changes, _ = run_mime(
        load_all(),
        {"kde"},
        manifest=manifest,
        config_home=tmp_path / "config",
        dry_run=True,
    )
    assert [change.action for change in changes] == [WRITE]
    assert not (tmp_path / "config").exists()


# -- sync integration ------------------------------------------------------


def test_sync_writes_the_manifest_and_refreshes_once(tmp_path: Path):
    index = source_index(tmp_path)
    manifest_path = tmp_path / "state" / "overrides.json"
    calls: list[Path] = []

    report = overrides.sync(
        index=index,
        ownership={"org.kde.dolphin.desktop": ("KDE",)},
        profiles=load_all(),
        installed={"kde"},
        manifest=Manifest(path=manifest_path),
        applications_dir=tmp_path / "apps",
        config_home=tmp_path / "config",
        now=NOW,
        refresh=lambda directory: calls.append(directory) or True,
    )

    assert report.count(WRITE) == 2  # one override, one MIME file
    assert select(report) == {OVERRIDE, MIME}
    assert report.refreshed and not report.refresh_missing
    assert calls == [tmp_path / "apps"]
    payload = json.loads(manifest_path.read_text())
    assert payload["overrides"]["org.kde.dolphin.desktop"]["written_at"] == STAMP
    assert payload["mimeapps"]["kde-mimeapps.list"]["written_at"] == STAMP


def select(report) -> set[str]:
    return {change.kind for change in report.changes}


def test_sync_with_no_changes_does_not_refresh(tmp_path: Path):
    index = source_index(tmp_path)
    manifest_path = tmp_path / "state" / "overrides.json"
    calls: list[Path] = []
    kwargs = dict(
        index=index,
        ownership={"org.kde.dolphin.desktop": ("KDE",)},
        profiles=load_all(),
        installed={"kde"},
        applications_dir=tmp_path / "apps",
        config_home=tmp_path / "config",
        now=NOW,
        refresh=lambda directory: calls.append(directory) or True,
    )
    overrides.sync(manifest=Manifest(path=manifest_path), **kwargs)
    calls.clear()

    report = overrides.sync(manifest=Manifest.read(manifest_path), **kwargs)
    assert report.changes == ()
    assert calls == []


def test_sync_reports_a_missing_refresh_binary(tmp_path: Path, monkeypatch):
    index = source_index(tmp_path)
    monkeypatch.setattr(overrides.shutil, "which", lambda _name: None)
    report = overrides.sync(
        index=index,
        ownership={"org.kde.dolphin.desktop": ("KDE",)},
        profiles=load_all(),
        installed=set(),
        manifest=Manifest(path=tmp_path / "manifest.json"),
        applications_dir=tmp_path / "apps",
        config_home=tmp_path / "config",
        now=NOW,
    )
    assert report.refresh_missing
    assert not report.refreshed


# -- undo ------------------------------------------------------------------


def synced(tmp_path: Path) -> tuple[Manifest, Path, Path]:
    index = source_index(tmp_path)
    manifest_path = tmp_path / "state" / "overrides.json"
    applications_dir = tmp_path / "apps"
    config_home = tmp_path / "config"
    overrides.sync(
        index=index,
        ownership={"org.kde.dolphin.desktop": ("KDE",)},
        profiles=load_all(),
        installed={"kde"},
        manifest=Manifest(path=manifest_path),
        applications_dir=applications_dir,
        config_home=config_home,
        now=NOW,
        refresh=lambda _directory: True,
    )
    return Manifest.read(manifest_path), applications_dir, config_home


def test_undo_removes_exactly_what_sync_wrote(tmp_path: Path):
    manifest, applications_dir, config_home = synced(tmp_path)
    calls: list[Path] = []

    report = overrides.undo(
        manifest=manifest,
        applications_dir=applications_dir,
        config_home=config_home,
        refresh=lambda directory: calls.append(directory) or True,
    )

    assert report.count(REMOVE) == 2
    assert not (applications_dir / "org.kde.dolphin.desktop").exists()
    assert not (config_home / "kde-mimeapps.list").exists()
    assert calls == [applications_dir]
    restored = Manifest.read(manifest.path)
    assert restored.overrides == {}
    assert restored.mimeapps == {}


def test_undo_refuses_an_edited_target(tmp_path: Path):
    manifest, applications_dir, config_home = synced(tmp_path)
    target = applications_dir / "org.kde.dolphin.desktop"
    target.write_text("edited\n")

    report = overrides.undo(
        manifest=manifest,
        applications_dir=applications_dir,
        config_home=config_home,
        refresh=lambda _directory: True,
    )

    assert report.count(CONFLICT) == 1
    assert target.read_text() == "edited\n"
    assert Manifest.read(manifest.path).overrides  # record kept for a later --force


def test_undo_force_removes_an_edited_target(tmp_path: Path):
    manifest, applications_dir, config_home = synced(tmp_path)
    target = applications_dir / "org.kde.dolphin.desktop"
    target.write_text("edited\n")

    report = overrides.undo(
        manifest=manifest,
        applications_dir=applications_dir,
        config_home=config_home,
        force=True,
        refresh=lambda _directory: True,
    )

    assert report.count(CONFLICT) == 0
    assert not target.exists()
    assert Manifest.read(manifest.path).overrides == {}


def test_undo_prunes_a_target_that_is_already_gone(tmp_path: Path):
    manifest, applications_dir, config_home = synced(tmp_path)
    (applications_dir / "org.kde.dolphin.desktop").unlink()

    report = overrides.undo(
        manifest=manifest,
        applications_dir=applications_dir,
        config_home=config_home,
        refresh=lambda _directory: True,
    )

    assert report.count(REMOVE) == 2
    assert Manifest.read(manifest.path).overrides == {}


def test_undo_never_deletes_the_users_global_mimeapps_list(tmp_path: Path):
    config = tmp_path / "config"
    config.mkdir()
    global_file = config / "mimeapps.list"
    global_file.write_text("[Default Applications]\n")
    record = MimeRecord(
        path=str(global_file), sha256="x", profile="kde", written_at=STAMP
    )
    manifest = Manifest(
        path=tmp_path / "manifest.json",
        mimeapps={"mimeapps.list": record},
    )

    report = overrides.undo(
        manifest=manifest, config_home=config, refresh=lambda _directory: True
    )

    assert report.count(CONFLICT) == 1
    assert global_file.exists()


def test_undo_refuses_a_target_outside_the_applications_dir(tmp_path: Path):
    outside = tmp_path / "elsewhere.desktop"
    outside.write_text("keep me")
    record = OverrideRecord(
        source="/usr/share/applications/x.desktop",
        source_sha256="a",
        target=str(outside),
        target_sha256="b",
        tokens=("KDE",),
        written_at=STAMP,
    )
    manifest = Manifest(path=tmp_path / "manifest.json", overrides={"x.desktop": record})

    report = overrides.undo(
        manifest=manifest,
        applications_dir=tmp_path / "apps",
        config_home=tmp_path / "config",
        refresh=lambda _directory: True,
    )

    assert report.count(CONFLICT) == 1
    assert outside.read_text() == "keep me"


def test_undo_does_not_remove_a_parent_symlink_target(tmp_path: Path):
    applications_dir = tmp_path / "apps"
    applications_dir.mkdir()
    outside = tmp_path / "outside.desktop"
    outside.write_text("keep me")
    (applications_dir / "x.desktop").symlink_to(outside)
    record = OverrideRecord(
        source="/usr/share/applications/x.desktop",
        source_sha256="a",
        target=str(applications_dir / "x.desktop"),
        target_sha256="b",
        tokens=("KDE",),
        written_at=STAMP,
    )
    manifest = Manifest(path=tmp_path / "manifest.json", overrides={"x.desktop": record})

    report = overrides.undo(
        manifest=manifest,
        applications_dir=applications_dir,
        config_home=tmp_path / "config",
        force=True,
        refresh=lambda _directory: True,
    )

    assert report.count(REMOVE) == 1
    assert outside.read_text() == "keep me"


def test_report_json_shape():
    report = overrides.SyncReport(
        changes=(Change(OVERRIDE, "a.desktop", WRITE, "why"),),
        dry_run=True,
        refreshed=False,
        refresh_missing=True,
    )
    payload = report.to_json()
    assert payload["dry_run"] is True
    assert payload["counts"] == {"write": 1, "remove": 0, "skip": 0, "conflict": 0}
    assert payload["changes"] == [
        {"kind": "override", "name": "a.desktop", "action": "write", "reason": "why"}
    ]
    assert payload["refresh"] == {"ok": False, "missing": True}
    assert report.has_conflicts is False


def test_render_mime_rejects_newlines():
    with pytest.raises(OverrideError, match="newline"):
        overrides.render_mime({"text/plain": "x.desktop\nevil=1"})


def test_mime_filename_is_lowercased(tmp_path: Path):
    profiles = load_all()
    assert overrides.mime_filename(profiles["kde"]) == "kde-mimeapps.list"
    assert overrides.mime_filename(profiles["hyprland"]) == "hyprland-mimeapps.list"


def test_mode_of_written_override_is_0644(tmp_path: Path):
    index = source_index(tmp_path)
    previous = os.umask(0o077)
    try:
        run_sync(
            index,
            {"org.kde.dolphin.desktop": ("KDE",)},
            manifest=Manifest(path=tmp_path / "manifest.json"),
            applications_dir=tmp_path / "apps",
        )
    finally:
        os.umask(previous)
    assert stat.S_IMODE(target(tmp_path).stat().st_mode) == 0o644
