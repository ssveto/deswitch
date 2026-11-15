from deswitch.core.detect import System
from deswitch.core.dm import decide, excluded_for, installed_managers
from deswitch.core.profiles import load
from fakes import FakePacman

BASE = dict(
    os_id="arch",
    family=("arch",),
    display_manager=None,
    sessions={},
    launchers=(),
    root_fs="ext4",
    snapshot_tools=(),
    current_desktop="",
)


def system(**overrides) -> System:
    return System(**{**BASE, **overrides})


def test_active_display_manager_is_kept_and_others_are_excluded():
    decision = decide(load("kde"), system(display_manager="gdm"), FakePacman())

    assert decision.action == "keep"
    assert decision.enable is None
    assert decision.active == "gdm"
    assert "sddm" in decision.exclude
    assert "sddm-kcm" in decision.exclude
    assert "gdm" not in decision.exclude


def test_unknown_active_display_manager_is_kept_but_not_managed():
    decision = decide(load("kde"), system(display_manager="greetd"), FakePacman())

    assert decision.action == "keep"
    assert decision.chosen is None
    assert "greetd" not in decision.exclude
    assert "sddm" in decision.exclude
    assert "not managed" in decision.reason


def test_installed_but_disabled_display_manager_is_enabled():
    decision = decide(load("kde"), system(), FakePacman(installed=("gdm",)))

    assert decision.action == "enable"
    assert decision.enable == "gdm"
    assert decision.install == ()
    assert "sddm" in decision.exclude


def test_profile_preference_wins_when_several_managers_are_installed():
    pacman = FakePacman(installed=("sddm", "gdm"))

    kde = decide(load("kde"), system(), pacman)
    gnome = decide(load("gnome"), system(), pacman)
    hyprland = decide(load("hyprland"), system(), pacman)

    assert kde.enable == "sddm"
    assert gnome.enable == "gdm"
    assert hyprland.enable == "sddm"


def test_missing_display_manager_is_installed_for_a_full_desktop():
    decision = decide(load("kde"), system(), FakePacman())

    assert decision.action == "install"
    assert decision.install == ("sddm",)
    assert decision.enable == "sddm"
    assert "gdm" in decision.exclude


def test_compositor_without_a_display_manager_stays_at_a_tty():
    decision = decide(load("hyprland"), system(), FakePacman())

    assert decision.action == "none"
    assert decision.enable is None
    assert decision.install == ()
    assert "TTY" in decision.reason


def test_explicit_none_skips_management_even_when_one_is_installed():
    decision = decide(load("kde"), system(), FakePacman(installed=("sddm",)), request="none")

    assert decision.action == "none"
    assert decision.enable is None
    assert "disabled" in decision.reason


def test_installed_managers_only_reports_registry_primaries():
    assert installed_managers(FakePacman(installed=("sddm", "gdm"))) == frozenset(
        {"sddm", "gdm"}
    )
    assert installed_managers(FakePacman(installed=("lightdm",))) == frozenset({"lightdm"})


def test_excluded_for_none_covers_every_registry_package():
    excluded = excluded_for(None)
    assert "sddm" in excluded
    assert "sddm-kcm" in excluded
    assert "gdm" in excluded
    assert "lightdm" in excluded
