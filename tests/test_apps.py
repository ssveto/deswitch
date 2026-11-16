from __future__ import annotations

from pathlib import Path

import pytest

from deswitch.core import apps
from deswitch.core.desktop import Entry
from deswitch.core.profiles import parse

ENTRY = """\
[Desktop Entry]
Type=Application
Name={name}
Exec=true
{categories}
"""


def write_entry(directory: Path, relative: str, *, categories: str = "", name: str = "X") -> Path:
    path = directory / "applications" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ENTRY.format(name=name, categories=categories))
    return path


def profile(profile_id: str, token: str, *, owns=(), categories=()):
    return parse(
        {
            "profile": {
                "id": profile_id,
                "name": profile_id,
                "desktop_token": token,
            },
            "packages": {
                "arch": {
                    "core": [f"{profile_id}-core"],
                    "recommended": [f"{profile_id}-recommended"],
                    "full": [f"{profile_id}-full"],
                }
            },
            "apps": {"owns": list(owns), "categories": list(categories)},
        },
        profile_id,
    )


# -- data dirs and index ---------------------------------------------------


def test_xdg_data_dirs_uses_the_environment(monkeypatch, tmp_path: Path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setenv("XDG_DATA_DIRS", f"{first}:{second}")
    assert apps.xdg_data_dirs()[:2] == (first, second)


def test_xdg_data_dirs_defaults_when_unset(monkeypatch):
    monkeypatch.delenv("XDG_DATA_DIRS", raising=False)
    assert apps.xdg_data_dirs()[:2] == (Path("/usr/local/share"), Path("/usr/share"))


def test_xdg_data_dirs_ignores_relative_entries(monkeypatch, tmp_path: Path):
    valid = tmp_path / "valid"
    valid.mkdir()
    monkeypatch.setenv("XDG_DATA_DIRS", f"relative/path:{valid}:~/.local/share")
    assert valid in apps.xdg_data_dirs()
    assert Path("relative/path").absolute() not in apps.xdg_data_dirs()


def test_xdg_data_dirs_falls_back_to_the_default_for_only_relative_values(monkeypatch):
    monkeypatch.setenv("XDG_DATA_DIRS", "relative/path")
    assert apps.xdg_data_dirs()[:2] == (Path("/usr/local/share"), Path("/usr/share"))


def test_xdg_data_dirs_never_adds_the_target_dir(monkeypatch, tmp_path: Path):
    data_home = tmp_path / "data"
    (data_home / "applications").mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "sys"))
    assert data_home not in apps.xdg_data_dirs()


def test_flatpak_exports_are_included_only_when_they_exist(monkeypatch, tmp_path: Path):
    system = tmp_path / "flatpak-system"
    monkeypatch.setattr(apps, "FLATPAK_SYSTEM_EXPORTS", system)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "sys"))

    assert system not in apps.xdg_data_dirs()

    system.mkdir()
    assert system in apps.xdg_data_dirs()

    user = tmp_path / "home" / "flatpak" / "exports" / "share"
    user.mkdir(parents=True)
    assert user in apps.xdg_data_dirs()


def test_build_index_flattens_nested_ids(tmp_path: Path):
    data = tmp_path / "share"
    write_entry(data, "sub/foo.desktop")
    index = apps.build_index((data,))
    assert index == {"sub-foo.desktop": data / "applications" / "sub" / "foo.desktop"}


def test_build_index_keeps_the_first_data_dir(tmp_path: Path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    a = write_entry(first, "foo.desktop")
    write_entry(second, "foo.desktop")
    assert apps.build_index((first, second))["foo.desktop"] == a


def test_build_index_keeps_symlinked_entries_and_skips_broken_links(tmp_path: Path):
    data = tmp_path / "share"
    real = tmp_path / "real.desktop"
    real.write_text(ENTRY.format(name="Real", categories=""))
    applications = data / "applications"
    applications.mkdir(parents=True)
    (applications / "linked.desktop").symlink_to(real)
    (applications / "broken.desktop").symlink_to(tmp_path / "missing.desktop")

    index = apps.build_index((data,))
    assert set(index) == {"linked.desktop"}


def test_build_index_follows_a_symlinked_data_dir(tmp_path: Path):
    real = tmp_path / "real"
    write_entry(real, "foo.desktop")
    link = tmp_path / "link"
    link.symlink_to(real, target_is_directory=True)
    assert "foo.desktop" in apps.build_index((link,))


def test_build_index_ignores_missing_dirs(tmp_path: Path):
    assert apps.build_index((tmp_path / "nope",)) == {}


def test_find_source(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "foo.desktop")
    index = apps.build_index((data,))
    assert apps.find_source("foo.desktop", index) == path
    assert apps.find_source("nope.desktop", index) is None


# -- ownership -------------------------------------------------------------


def test_curated_ownership_wins_over_package_ownership(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "dolphin.desktop")
    index = apps.build_index((data,))
    profiles = {
        "kde": profile("kde", "KDE", owns=("dolphin.desktop",)),
        "gnome": profile("gnome", "GNOME"),
    }
    installed = {"kde": frozenset(), "gnome": frozenset({"shared-pkg"})}

    owners = apps.ownership_map(index, profiles, installed, {path: "shared-pkg"})
    assert owners == {"dolphin.desktop": ("KDE",)}


def test_package_ownership_catches_entries_nobody_curated(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "org.kde.something.desktop")
    index = apps.build_index((data,))
    profiles = {"kde": profile("kde", "KDE")}

    owners = apps.ownership_map(
        index, profiles, {"kde": frozenset({"kdenlive"})}, {path: "kdenlive"}
    )
    assert owners == {"org.kde.something.desktop": ("KDE",)}


def test_shared_ids_get_the_sorted_union_of_tokens(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "shared.desktop")
    index = apps.build_index((data,))
    profiles = {
        "kde": profile("kde", "KDE"),
        "gnome": profile("gnome", "GNOME"),
    }
    installed = {"kde": frozenset({"shared"}), "gnome": frozenset({"shared"})}

    owners = apps.ownership_map(index, profiles, installed, {path: "shared"})
    assert owners == {"shared.desktop": ("GNOME", "KDE")}


def test_unowned_entries_are_left_alone(tmp_path: Path):
    data = tmp_path / "share"
    write_entry(data, "firefox.desktop")
    index = apps.build_index((data,))
    owners = apps.ownership_map(index, {"kde": profile("kde", "KDE")}, {}, {})
    assert owners == {}


def test_profiles_missing_from_state_are_ignored(tmp_path: Path):
    data = tmp_path / "share"
    write_entry(data, "dolphin.desktop")
    index = apps.build_index((data,))
    profiles = {
        "kde": profile("kde", "KDE", owns=("dolphin.desktop",)),
        "gnome": profile("gnome", "GNOME"),
    }
    owners = apps.ownership_map(index, profiles, {"gnome": frozenset()}, {})
    assert owners == {}


def test_unreadable_state_degrades_to_curated_rules(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "dolphin.desktop")
    write_entry(data, "kdenlive.desktop")
    index = apps.build_index((data,))
    profiles = {"kde": profile("kde", "KDE", owns=("dolphin.desktop",))}

    owners = apps.ownership_map(index, profiles, None, {path: "dolphin"})
    assert owners == {"dolphin.desktop": ("KDE",)}


def test_categories_only_corroborate_an_existing_owner(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "owned.desktop", categories="Categories=KDE;GNOME;")
    write_entry(data, "tagged.desktop", categories="Categories=KDE;")
    index = apps.build_index((data,))
    profiles = {
        "kde": profile("kde", "KDE", categories=("KDE",)),
        "gnome": profile("gnome", "GNOME", categories=("GNOME",)),
    }
    installed = {"kde": frozenset({"pkg"}), "gnome": frozenset()}

    owners = apps.ownership_map(index, profiles, installed, {path: "pkg"})
    assert owners == {"owned.desktop": ("GNOME", "KDE")}


def test_categories_never_make_an_entry_owned(tmp_path: Path):
    data = tmp_path / "share"
    write_entry(data, "tagged.desktop", categories="Categories=KDE;")
    index = apps.build_index((data,))
    profiles = {"kde": profile("kde", "KDE", categories=("KDE",))}
    assert apps.ownership_map(index, profiles, {"kde": frozenset()}, {}) == {}


def test_categories_veto_a_generic_tool_pulled_by_a_desktop(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "lstopo.desktop", categories="Categories=System;Monitor;")
    index = apps.build_index((data,))
    profiles = {"kde": profile("kde", "KDE", categories=("KDE",))}

    # hwloc is in KDE's package list, but the entry is not a KDE application.
    owners = apps.ownership_map(index, profiles, {"kde": frozenset({"hwloc"})}, {path: "hwloc"})
    assert owners == {}


def test_categories_do_not_rescue_a_vetoed_owner(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "generic.desktop", categories="Categories=GNOME;")
    index = apps.build_index((data,))
    profiles = {
        "kde": profile("kde", "KDE", categories=("KDE",)),
        "gnome": profile("gnome", "GNOME", categories=("GNOME",)),
    }
    installed = {"kde": frozenset({"pkg"}), "gnome": frozenset()}

    owners = apps.ownership_map(index, profiles, installed, {path: "pkg"})
    assert owners == {}


def test_an_entry_without_categories_is_not_vetoed(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "plain.desktop")
    index = apps.build_index((data,))
    profiles = {"kde": profile("kde", "KDE", categories=("KDE",))}

    owners = apps.ownership_map(index, profiles, {"kde": frozenset({"pkg"})}, {path: "pkg"})
    assert owners == {"plain.desktop": ("KDE",)}


def test_a_profile_without_categories_does_not_veto(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "compositor.desktop", categories="Categories=Utility;")
    index = apps.build_index((data,))
    profiles = {"hyprland": profile("hyprland", "Hyprland", categories=())}

    owners = apps.ownership_map(
        index, profiles, {"hyprland": frozenset({"pkg"})}, {path: "pkg"}
    )
    assert owners == {"compositor.desktop": ("Hyprland",)}


def test_ownership_lookup_tolerates_absolute_path_mismatch(tmp_path: Path):
    data = tmp_path / "share"
    path = write_entry(data, "foo.desktop")
    index = apps.build_index((data,))
    profiles = {"kde": profile("kde", "KDE")}

    # A package manager that echoes a lexically different but equivalent path.
    owners = apps.ownership_map(
        index,
        profiles,
        {"kde": frozenset({"pkg"})},
        {Path(str(path)): "pkg"},
    )
    assert owners == {"foo.desktop": ("KDE",)}


# -- visibility decision ---------------------------------------------------


def entry(text: str) -> Entry:
    return Entry.from_text(text)


def test_visibility_writes_when_the_source_has_no_directive():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nName=X\n"), ["KDE"])
    assert decision == apps.Visibility(apps.WRITE, ("KDE",), "no packager visibility directive")


def test_visibility_skips_hidden_entries():
    assert apps.decide_visibility(entry("[Desktop Entry]\nHidden=true\n"), ["KDE"]).action == (
        apps.SKIP
    )
    assert apps.decide_visibility(entry("[Desktop Entry]\nNoDisplay=true\n"), ["KDE"]).action == (
        apps.SKIP
    )


def test_visibility_skips_unowned_entries():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nName=X\n"), [])
    assert decision.action == apps.SKIP
    assert "no profile owns" in decision.reason


def test_visibility_skips_an_only_show_in_that_already_covers_the_owner():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nOnlyShowIn=KDE;\n"), ["KDE"])
    assert decision.action == apps.SKIP
    assert "already restricts" in decision.reason


def test_visibility_skips_when_only_show_in_excludes_the_owner():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nOnlyShowIn=GNOME;\n"), ["KDE"])
    assert decision.action == apps.SKIP
    assert "packager OnlyShowIn excludes KDE" in decision.reason


def test_visibility_skips_a_not_show_in_that_does_not_hit_the_owner():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nNotShowIn=GNOME;\n"), ["KDE"])
    assert decision.action == apps.SKIP
    assert "already excludes" in decision.reason


def test_visibility_skips_when_not_show_in_excludes_the_owner():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nNotShowIn=KDE;\n"), ["KDE"])
    assert decision.action == apps.SKIP
    assert "packager NotShowIn excludes KDE" in decision.reason


def test_visibility_skips_when_both_directives_are_present():
    decision = apps.decide_visibility(
        entry("[Desktop Entry]\nOnlyShowIn=KDE;\nNotShowIn=GNOME;\n"), ["KDE"]
    )
    assert decision.action == apps.SKIP
    assert "both" in decision.reason


def test_visibility_treats_duplicate_directives_as_packager_controlled():
    decision = apps.decide_visibility(
        entry("[Desktop Entry]\nOnlyShowIn=KDE;\nOnlyShowIn=GNOME;\n"), ["KDE"]
    )
    assert decision.action == apps.SKIP
    assert "duplicates" in decision.reason


def test_visibility_is_case_sensitive_and_sorts_multiple_owners():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nName=X\n"), ["kde", "KDE"])
    assert decision.tokens == ("KDE", "kde")

    skipped = apps.decide_visibility(entry("[Desktop Entry]\nOnlyShowIn=KDE;\n"), ["kde"])
    assert skipped.action == apps.SKIP


def test_visibility_empty_only_show_in_excludes_every_owner():
    decision = apps.decide_visibility(entry("[Desktop Entry]\nOnlyShowIn=\n"), ["KDE"])
    assert decision.action == apps.SKIP


def test_visibility_only_reads_the_desktop_entry_group():
    text = "[Desktop Entry]\nName=X\n[Desktop Action new]\nOnlyShowIn=GNOME;\n"
    assert apps.decide_visibility(entry(text), ["KDE"]).action == apps.WRITE


@pytest.mark.parametrize("key", ["OnlyShowIn", "NotShowIn"])
def test_visibility_ignores_localised_directives(key):
    text = f"[Desktop Entry]\n{key}[de]=GNOME;\n"
    assert apps.decide_visibility(entry(text), ["KDE"]).action == apps.WRITE
