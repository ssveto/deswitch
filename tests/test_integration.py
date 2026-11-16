"""Opt-in checks against the real package database.

Run with ``pytest -m integration`` on an Arch host. These are skipped by the
default ``addopts`` in ``pyproject.toml`` because they read the real pacman sync
database and will fail on a machine whose repositories are stale.
"""

from __future__ import annotations

import pytest

from deswitch.core.pkg.apt import Apt
from deswitch.core.pkg.arch import Pacman
from deswitch.core.profiles import TIERS, load, load_all

pytestmark = pytest.mark.integration


def _bare_system(display_manager: str | None):
    from deswitch.core.detect import System

    return System(
        os_id="arch",
        family=("arch",),
        display_manager=display_manager,
        sessions={},
        launchers=(),
        root_fs="ext4",
        snapshot_tools=(),
        current_desktop="",
    )


def test_every_profile_and_tier_resolves_against_the_real_repositories():
    pacman = Pacman()
    if not pacman.is_available():
        pytest.skip("pacman is not installed")

    failures: list[str] = []
    for profile in load_all().values():
        for tier in TIERS:
            result = pacman.resolve(profile.packages_for(tier, "arch"))
            if result.unknown or result.error:
                detail = result.error or ", ".join(result.unknown)
                failures.append(f"{profile.id}:{tier}: {detail}")

    assert not failures, "\n".join(failures)


def test_every_profile_and_tier_resolves_against_real_apt_indexes():
    apt = Apt()
    if not apt.is_available():
        pytest.skip("apt-get is not installed")

    failures: list[str] = []
    for profile in load_all().values():
        if "apt" not in profile.backends:
            continue
        for tier in TIERS:
            result = apt.resolve(profile.packages_for(tier, "apt"))
            if result.unknown or result.error:
                detail = result.error or ", ".join(result.unknown)
                failures.append(f"{profile.id}:{tier}: {detail}")

    assert not failures, "\n".join(failures)


def test_real_pacman_can_report_installed_packages():
    pacman = Pacman()
    if not pacman.is_available():
        pytest.skip("pacman is not installed")

    assert "bash" in pacman.installed(["bash", "definitely-not-a-real-package-xyz"])


def test_real_full_tier_does_not_install_a_foreign_display_manager():
    from deswitch.core.plan import build_plan

    pacman = Pacman()
    if not pacman.is_available():
        pytest.skip("pacman is not installed")

    plan = build_plan(load("kde"), "full", _bare_system("gdm"), pacman)

    assert "sddm" not in plan.packages
    assert "sddm-kcm" not in plan.packages
    assert "sddm-kcm" in plan.excluded
    assert plan.display_manager.action == "keep"
    assert plan.display_manager.enable is None
