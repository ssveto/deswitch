import pytest

from deswitch.core.detect import System
from deswitch.core.pkg import PackageManagerError, for_system, manager_by_id
from deswitch.core.pkg.apt import Apt
from deswitch.core.pkg.arch import Pacman
from deswitch.core.pkg.base import KNOWN_BACKENDS


def system(*family: str, os_id: str | None = None):
    return System(
        os_id=os_id or (family[0] if family else "unknown"),
        family=family,
        display_manager=None,
        sessions={},
        launchers=(),
        root_fs=None,
        snapshot_tools=(),
        current_desktop="",
    )


def test_known_backends_are_implemented():
    assert isinstance(manager_by_id("arch"), Pacman)
    assert isinstance(manager_by_id("apt"), Apt)
    assert set(KNOWN_BACKENDS) == {"arch", "apt"}


def test_unknown_backend_is_rejected():
    with pytest.raises(PackageManagerError, match="unknown package-manager backend"):
        manager_by_id("zypper")


@pytest.mark.parametrize(
    ("family", "expected"),
    [
        (("endeavouros", "arch"), Pacman),
        (("cachyos", "arch"), Pacman),
        (("debian",), Apt),
        (("ubuntu", "debian"), Apt),
        (("linuxmint", "ubuntu", "debian"), Apt),
    ],
)
def test_os_release_family_selects_the_backend(family, expected):
    assert isinstance(for_system(system(*family)), expected)


def test_an_unknown_family_falls_back_to_an_installed_manager(monkeypatch):
    monkeypatch.setattr(Pacman, "is_available", lambda _self: False)
    monkeypatch.setattr(Apt, "is_available", lambda _self: True)
    assert isinstance(for_system(system("fedora")), Apt)


def test_no_usable_backend_is_an_explicit_error(monkeypatch):
    monkeypatch.setattr(Pacman, "is_available", lambda _self: False)
    monkeypatch.setattr(Apt, "is_available", lambda _self: False)
    with pytest.raises(PackageManagerError, match="no supported package manager for fedora"):
        for_system(system("fedora"))
