import tomllib

import pytest

from deswitch.core.detect import System
from deswitch.core.plan import (
    PLAN_VERSION,
    DisplayManagerPlan,
    Plan,
    PlanError,
    SnapshotPlan,
    build_plan,
    expand_groups,
)
from deswitch.core.profiles import DEFAULT_TIER, load
from deswitch.core.profiles import parse as profiles_parse
from fakes import FakePacman


def profile_from_text(text: str):
    return profiles_parse(tomllib.loads(text))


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


def test_default_tier_is_recommended():
    assert DEFAULT_TIER == "recommended"


def test_expand_groups_is_order_preserving_and_deduplicates():
    groups = {"plasma": ("plasma-desktop", "sddm-kcm"), "kde-applications": ("dolphin",)}
    assert expand_groups(("plasma", "dolphin", "kde-applications"), groups) == (
        "plasma-desktop",
        "sddm-kcm",
        "dolphin",
    )
    assert expand_groups(("kitty",), groups) == ("kitty",)


def test_build_plan_resolves_before_asking_for_root():
    profile = load("hyprland")
    plan = build_plan(
        profile,
        "core",
        SYSTEM,
        FakePacman(resolved=("hyprland", "hyprpolkitagent"), download_bytes=2048),
    )
    assert plan.packages == ("hyprland", "hyprpolkitagent")
    assert plan.download_bytes == 2048
    assert plan.profile == "hyprland"
    assert plan.tier == "core"
    assert plan.is_noop is False


def test_build_plan_records_what_was_already_there():
    profile = load("hyprland")
    requested = profile.packages_for("core")
    already = requested[:2]
    plan = build_plan(profile, "core", SYSTEM, FakePacman(installed=already))
    assert set(plan.previously_present) == set(already)
    # never installed again, and never offered for removal
    for name in already:
        assert name not in plan.packages


def test_build_plan_noop_when_nothing_to_install():
    plan = build_plan(load("hyprland"), "core", SYSTEM, FakePacman(resolved=()))
    assert plan.is_noop


def test_plan_that_only_enables_a_display_manager_is_not_a_noop():
    plan = Plan(
        profile="kde",
        tier="core",
        display_manager=DisplayManagerPlan(enable="sddm"),
    )
    assert not plan.is_noop


def test_snapshot_is_automatic_on_btrfs_with_snapper():
    plan = build_plan(load("hyprland"), "core", SYSTEM, FakePacman())
    assert plan.snapshot == SnapshotPlan(requested=True, tool="snapper", config="root")


def test_snapshot_unavailable_without_btrfs_or_tool():
    no_btrfs = System(**{**SYSTEM.__dict__, "root_fs": "ext4"})
    assert build_plan(load("hyprland"), "core", no_btrfs, FakePacman()).snapshot.requested is False

    no_tool = System(**{**SYSTEM.__dict__, "snapshot_tools": ()})
    assert build_plan(load("hyprland"), "core", no_tool, FakePacman()).snapshot.requested is False


def test_existing_display_manager_is_never_replaced():
    plan = build_plan(load("kde"), "core", SYSTEM, FakePacman())
    dm = plan.display_manager
    assert dm.existing == "greetd"
    assert dm.enable is None
    assert dm.action == "keep"
    assert "not managed" in dm.reason


def test_display_manager_offered_only_when_none_exists():
    bare = System(**{**SYSTEM.__dict__, "display_manager": None})

    # No DM at all: KDE is a full desktop, so install the neutral default.
    install = build_plan(load("kde"), "core", bare, FakePacman(resolved=("sddm",)))
    assert install.display_manager.enable == "sddm"
    assert install.display_manager.action == "install"

    # An installed but disabled DM is enabled, not duplicated.
    enable = build_plan(
        load("kde"), "core", bare, FakePacman(resolved=(), installed=("sddm",))
    )
    assert enable.display_manager.enable == "sddm"
    assert enable.display_manager.action == "enable"

    # A compositor with no DM is left at a TTY unless a DM is already installed.
    none = build_plan(load("hyprland"), "core", bare, FakePacman(resolved=()))
    assert none.display_manager.enable is None
    assert none.display_manager.action == "none"

    enabled = build_plan(
        load("hyprland"), "core", bare, FakePacman(resolved=(), installed=("gdm",))
    )
    assert enabled.display_manager.enable == "gdm"
    assert enabled.display_manager.action == "enable"


def test_foreign_display_manager_is_removed_from_the_expanded_set():
    bare = System(**{**SYSTEM.__dict__, "display_manager": None})
    pacman = FakePacman(
        groups={"gnome": ("gdm", "nautilus")},
        resolved=("sddm", "nautilus"),
    )
    plan = build_plan(load("gnome"), "full", bare, pacman)

    assert plan.display_manager.enable == "sddm"
    assert plan.excluded == ("gdm",)
    assert "gdm" not in plan.packages
    assert "sddm" in plan.packages


def test_active_display_manager_excludes_other_managers():
    system = System(**{**SYSTEM.__dict__, "display_manager": "gdm"})
    pacman = FakePacman(
        groups={"plasma": ("plasma-desktop", "sddm-kcm", "sddm")},
        resolved=("plasma-desktop",),
    )
    plan = build_plan(load("kde"), "full", system, pacman)

    assert plan.display_manager.action == "keep"
    assert plan.display_manager.enable is None
    assert set(plan.excluded) == {"sddm", "sddm-kcm"}
    assert "sddm" not in plan.packages
    assert "sddm-kcm" not in plan.packages


def test_foreign_display_manager_pulled_as_a_dependency_is_an_error():
    system = System(**{**SYSTEM.__dict__, "display_manager": "gdm"})
    pacman = FakePacman(
        groups={"plasma": ("plasma-desktop", "sddm-kcm")},
        resolved=("plasma-desktop", "sddm"),
    )

    with pytest.raises(PlanError, match="required as dependencies"):
        build_plan(load("kde"), "full", system, pacman)


def test_resolve_gets_expanded_names_not_group_names():
    bare = System(**{**SYSTEM.__dict__, "display_manager": None})
    pacman = FakePacman(
        groups={"plasma": ("plasma-desktop", "sddm-kcm")},
        resolved=("plasma-desktop", "sddm-kcm", "sddm"),
    )
    build_plan(load("kde"), "full", bare, pacman)

    selected = pacman.resolve_calls[0]
    assert "plasma" not in selected
    assert "plasma-desktop" in selected
    assert "sddm-kcm" in selected
    assert "sddm" in selected
    assert "gdm" not in selected


def test_unresolvable_package_is_an_error_not_a_guess():
    with pytest.raises(PlanError, match="cannot resolve"):
        build_plan(load("kde"), "core", SYSTEM, FakePacman(unknown=("kde-foo",)))


def test_json_round_trip():
    plan = build_plan(load("gnome"), "recommended", SYSTEM, FakePacman(resolved=("nautilus",)))
    payload = plan.to_json()
    assert payload["plan_version"] == PLAN_VERSION
    assert payload["package_manager"] == "arch"
    assert Plan.from_json(payload) == plan


def test_build_plan_uses_the_backends_package_list():
    class FakeApt(FakePacman):
        id = "apt"
        binary = "apt-get"

    apt = FakeApt(resolved=("thunar",))
    plan = build_plan(load("xfce"), "core", SYSTEM, apt)

    assert plan.package_manager == "apt"
    selected = apt.resolve_calls[0]
    # The apt seeds are the Debian names, not the Arch ones.
    assert "xfce4" in selected
    assert "exo" not in selected


def test_a_profile_without_a_backend_list_fails_before_resolving():
    from deswitch.core.profiles import ProfileError

    class FakeApt(FakePacman):
        id = "apt"
        binary = "apt-get"

    with pytest.raises(ProfileError, match="no package list for backend"):
        build_plan(load("hyprland"), "core", SYSTEM, FakeApt())


def test_json_rejects_wrong_version():
    with pytest.raises(PlanError, match="plan_version"):
        Plan.from_json({"plan_version": 99, "profile": "kde", "tier": "core"})


@pytest.mark.parametrize(
    "payload",
    [
        {"plan_version": 1, "profile": "../../etc/passwd", "tier": "core"},
        {"plan_version": 1, "profile": "kde", "tier": "everything"},
        {"plan_version": 1, "profile": "kde", "tier": "core", "packages": ["--force"]},
        {"plan_version": 1, "profile": "kde", "tier": "core", "packages": "nope"},
        {"plan_version": 1, "profile": "", "tier": "core"},
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "display_manager": {"enable": "../../evil"},
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "snapshot": {"requested": True, "tool": "rm"},
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "snapshot": {"requested": True, "tool": "snapper", "config": "../../etc"},
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "snapshot": {"requested": True, "tool": "snapper", "config": True},
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "display_manager": {"enable": True},
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "display_manager": {"existing": "gdm", "enable": "sddm"},
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "package_manager": "zypper",
        },
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "package_manager": True,
        },
    ],
)
def test_json_rejects_hostile_input(payload):
    """The helper runs as root with a payload from an unprivileged process."""
    with pytest.raises(PlanError):
        Plan.from_json(payload)


def test_json_defaults_are_lenient_about_unknown_fields():
    plan = Plan.from_json(
        {
            "plan_version": 1,
            "profile": "kde",
            "tier": "core",
            "packages": ["dolphin"],
            "surprise": {"nested": True},
            "snapshot": {"requested": "yes", "tool": "snapper"},
        }
    )
    assert plan.snapshot.requested is True
    assert plan.snapshot.tool == "snapper"
    assert plan.warnings == ()


COMPOSITOR = """
[profile]
id = "compositor"
name = "Compositor"
desktop_token = "Compositor"

[packages.arch]
core = ["compositor-bin"]
recommended = ["launcher"]
full = ["terminal"]
"""

COMPOSITOR_WITH_POLKIT = COMPOSITOR.replace(
    'core = ["compositor-bin"]', 'core = ["compositor-bin", "hyprpolkitagent"]'
)


def test_a_compositor_without_a_polkit_agent_warns():
    system = System(**{**SYSTEM.__dict__, "display_manager": None, "polkit_agent": None})
    plan = build_plan(
        profile_from_text(COMPOSITOR), "core", system, FakePacman(resolved=())
    )
    assert len(plan.warnings) == 1
    assert "polkit" in plan.warnings[0]


def test_a_detected_polkit_agent_suppresses_the_warning():
    system = System(
        **{
            **SYSTEM.__dict__,
            "display_manager": None,
            "polkit_agent": "hyprpolkitagent",
        }
    )
    plan = build_plan(
        profile_from_text(COMPOSITOR), "core", system, FakePacman(resolved=())
    )
    assert plan.warnings == ()


def test_a_profile_that_installs_a_polkit_agent_does_not_warn():
    system = System(**{**SYSTEM.__dict__, "display_manager": None, "polkit_agent": None})
    plan = build_plan(
        profile_from_text(COMPOSITOR_WITH_POLKIT),
        "core",
        system,
        FakePacman(resolved=()),
    )
    assert plan.warnings == ()


def test_a_desktop_profile_does_not_get_the_polkit_warning():
    system = System(**{**SYSTEM.__dict__, "display_manager": None, "polkit_agent": None})
    plan = build_plan(load("kde"), "core", system, FakePacman(resolved=("sddm",)))
    assert plan.warnings == ()


def test_a_broken_display_manager_symlink_is_warned_about():
    system = System(
        **{
            **SYSTEM.__dict__,
            "display_manager": "sddm",
            "display_manager_broken": True,
        }
    )
    plan = build_plan(load("kde"), "core", system, FakePacman())
    assert any("broken symlink" in warning for warning in plan.warnings)
    assert any("sddm" in warning for warning in plan.warnings)


def test_warnings_are_part_of_the_plan_json():
    plan = Plan(profile="kde", tier="core", warnings=("watch out",))
    payload = plan.to_json()
    assert payload["warnings"] == ["watch out"]
    assert Plan.from_json(payload) == plan
