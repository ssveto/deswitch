from __future__ import annotations

import pytest

from deswitch.core.profiles import load_all
from deswitch.core.validation import (
    ValidationError,
    validate_apps,
    validate_packages,
    validate_profile_fields,
)


def fields(**overrides):
    values = {
        "profile_id": "kde",
        "name": "KDE Plasma",
        "desktop_token": "KDE",
        "session_files": ["/usr/share/wayland-sessions/plasma.desktop"],
        "display_managers": ["sddm"],
        "source": "kde.toml",
    }
    values.update(overrides)
    return values


# -- bundled data ----------------------------------------------------------


def test_every_bundled_profile_passes_validation():
    profiles = load_all()
    assert set(profiles) == {
        "kde",
        "gnome",
        "hyprland",
        "niri",
        "xfce",
        "lxqt",
        "cinnamon",
        "sway",
    }
    for profile in profiles.values():
        validate_profile_fields(
            profile_id=profile.id,
            name=profile.name,
            desktop_token=profile.desktop_token,
            session_files=profile.session_files,
            display_managers=profile.display_managers,
            source=profile.id,
        )
        validate_apps(profile.apps.owns, profile.apps.defaults, source=profile.id)
        for backend, tiers in profile.packages.items():
            validate_packages(tiers, source=f"{profile.id}:{backend}")


def test_bundled_app_defaults_are_well_formed():
    for profile in load_all().values():
        for mime_type, desktop_id in profile.apps.defaults.items():
            assert "/" in mime_type
            assert desktop_id.endswith(".desktop")
            assert desktop_id in profile.apps.owns or profile.apps.owns == ()


# -- identity --------------------------------------------------------------


@pytest.mark.parametrize("profile_id", ["KDE", "kde plasma", "../kde", "", "-kde"])
def test_invalid_profile_ids_are_rejected(profile_id):
    with pytest.raises(ValidationError, match="profile id"):
        validate_profile_fields(**fields(profile_id=profile_id))


@pytest.mark.parametrize("token", ["", "-KDE", "KDE Plasma", "KDE/Plasma", "kde\n"])
def test_invalid_desktop_tokens_are_rejected(token):
    with pytest.raises(ValidationError, match="desktop_token"):
        validate_profile_fields(**fields(desktop_token=token))


@pytest.mark.parametrize(
    "session",
    [
        "usr/share/wayland-sessions/plasma.desktop",
        "/usr/share/wayland-sessions/plasma",
        "~/x.desktop",
    ],
)
def test_session_files_must_be_absolute_desktop_files(session):
    with pytest.raises(ValidationError, match="session file"):
        validate_profile_fields(**fields(session_files=[session]))


def test_display_manager_names_are_validated():
    with pytest.raises(ValidationError, match="display manager"):
        validate_profile_fields(**fields(display_managers=["SDDM"]))
    with pytest.raises(ValidationError, match="display manager"):
        validate_profile_fields(**fields(display_managers=["greetd.service"]))


def test_blank_profile_name_is_rejected():
    with pytest.raises(ValidationError, match="name"):
        validate_profile_fields(**fields(name="   "))


def test_valid_fields_pass():
    validate_profile_fields(**fields())


# -- apps ------------------------------------------------------------------


def test_apps_owns_must_be_flat_desktop_ids():
    with pytest.raises(ValidationError, match="flat"):
        validate_apps(["sub/foo.desktop"], {})
    with pytest.raises(ValidationError, match="flat"):
        validate_apps(["foo"], {})
    with pytest.raises(ValidationError, match="flat"):
        validate_apps(["..\\foo.desktop"], {})


def test_duplicate_apps_owns_are_rejected():
    with pytest.raises(ValidationError, match="twice"):
        validate_apps(["a.desktop", "a.desktop"], {})


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("textplain", "a.desktop"),
        ("text/plain", "a"),
        ("text/plain", "a.desktop\nEvil=1"),
        ("text/plain", "a.desktop\r"),
    ],
)
def test_invalid_app_defaults_are_rejected(key, value):
    with pytest.raises(ValidationError, match="apps.defaults"):
        validate_apps((), {key: value})


# -- packages --------------------------------------------------------------


def test_invalid_package_names_are_rejected():
    with pytest.raises(ValidationError, match="invalid name"):
        validate_packages({"core": ["-rf"], "recommended": ["b"], "full": ["c"]})
    with pytest.raises(ValidationError, match="invalid name"):
        validate_packages({"core": ["pkg with space"], "recommended": ["b"], "full": ["c"]})


def test_duplicate_packages_within_a_tier_are_rejected():
    with pytest.raises(ValidationError, match="twice"):
        validate_packages({"core": ["a", "a"], "recommended": ["b"], "full": ["c"]})


def test_packages_must_not_repeat_across_cumulative_tiers():
    with pytest.raises(ValidationError, match="cumulative"):
        validate_packages({"core": ["a"], "recommended": ["a"], "full": ["c"]})


def test_group_seeds_are_valid_package_names():
    # `plasma` and `kde-applications` are pacman groups, but they are still
    # passed to pacman as names and must satisfy the same format.
    validate_packages(
        {
            "core": ["plasma-desktop"],
            "recommended": ["dolphin"],
            "full": ["plasma", "kde-applications"],
        }
    )
