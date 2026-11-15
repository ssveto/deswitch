import subprocess

import pytest

from deswitch.core.pkg.arch import Pacman
from deswitch.core.pkg.base import PackageManagerError, Resolved, human_bytes
from fakes import FakeRunner


def test_installed_returns_only_satisfied_names():
    runner = FakeRunner(returncode=127, stdout="missing\n")
    pacman = Pacman(runner=runner)

    assert pacman.installed(["bash", "missing"]) == frozenset({"bash"})
    assert runner.calls[0] == ["pacman", "-T", "--", "bash", "missing"]


def test_installed_fails_closed_on_a_real_error():
    runner = FakeRunner(returncode=1, stderr="error: could not lock database\n")
    with pytest.raises(PackageManagerError, match="could not lock database"):
        Pacman(runner=runner).installed(["bash"])


def test_installed_empty_input_never_calls_pacman():
    runner = FakeRunner()
    assert Pacman(runner=runner).installed([]) == frozenset()
    assert runner.calls == []


def test_every_call_forces_a_stable_locale_and_closed_stdin():
    runner = FakeRunner()
    Pacman(runner=runner).installed(["bash"])

    kwargs = runner.kwargs[0]
    assert kwargs["env"]["LC_ALL"] == "C"
    assert kwargs["env"]["LANG"] == "C"
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == 120


def test_resolve_parses_names_and_sizes():
    runner = FakeRunner(stdout="kconfig 556891\nkcoreaddons 796076\n")
    result = Pacman(runner=runner).resolve(["dolphin"])

    assert result == Resolved(packages=("kconfig", "kcoreaddons"), download_bytes=1352967)
    argv = runner.calls[0]
    assert argv[:7] == [
        "pacman",
        "-Sp",
        "--needed",
        "--noconfirm",
        "--color=never",
        "--print-format",
        "%n %s",
    ]
    assert argv[-2:] == ["--", "dolphin"]


def test_resolve_ignores_non_package_lines():
    runner = FakeRunner(stdout="warning: something\n:: choosing provider\nkconfig 10\n")
    result = Pacman(runner=runner).resolve(["dolphin"])
    assert result.packages == ("kconfig",)
    assert result.download_bytes == 10


def test_resolve_keeps_valid_results_when_one_name_is_unknown():
    runner = FakeRunner(
        responses=[
            (1, "", "error: target not found: nosuchpkg\n"),
            (0, "dolphin 1024\n", ""),
        ]
    )
    result = Pacman(runner=runner).resolve(["dolphin", "nosuchpkg"])

    assert result.packages == ("dolphin",)
    assert result.download_bytes == 1024
    assert result.unknown == ("nosuchpkg",)
    assert result.error is None
    assert runner.calls[1][-2:] == ["--", "dolphin"]


def test_resolve_all_unknown_does_not_retry():
    runner = FakeRunner(returncode=1, stderr="error: target not found: nosuchpkg\n")
    result = Pacman(runner=runner).resolve(["nosuchpkg"])

    assert result.packages == ()
    assert result.unknown == ("nosuchpkg",)
    assert result.error is not None
    assert len(runner.calls) == 1


def test_resolve_reports_a_dependency_error_without_inventing_unknown_names():
    detail = "error: failed to prepare transaction (could not satisfy dependencies)\n"
    runner = FakeRunner(returncode=1, stderr=detail)
    result = Pacman(runner=runner).resolve(["plasma"])

    assert result.packages == ()
    assert result.unknown == ()
    assert detail.strip() in (result.error or "")


def test_resolve_empty_input_never_calls_pacman():
    runner = FakeRunner()
    assert Pacman(runner=runner).resolve([]) == Resolved()
    assert runner.calls == []


def test_owner_parses_the_english_marker_and_ignores_the_exit_code():
    runner = FakeRunner(stdout="/usr/bin/pacman is owned by pacman 7.1.0-1\n")
    assert Pacman(runner=runner).owner("/usr/bin/pacman") == "pacman"
    assert runner.calls[0] == ["pacman", "-Qo", "--", "/usr/bin/pacman"]


def test_owner_returns_none_when_nothing_owns_the_path():
    runner = FakeRunner(returncode=1, stderr="error: No package owns /nope\n")
    assert Pacman(runner=runner).owner("/nope") is None


def test_owners_mixes_owned_and_unowned_paths_in_one_call(tmp_path):
    owned = tmp_path / "a.desktop"
    unowned = tmp_path / "b.desktop"
    runner = FakeRunner(
        returncode=1,
        stdout=f"{owned} is owned by dolphin 25.08.1-1\n",
        stderr=f"error: No package owns {unowned}\n",
    )

    result = Pacman(runner=runner).owners([owned, unowned])

    assert result == {owned: "dolphin"}
    assert len(runner.calls) == 1
    assert runner.calls[0] == ["pacman", "-Qo", "--", str(owned), str(unowned)]


def test_owners_parses_stdout_even_when_pacman_exits_nonzero(tmp_path):
    path = tmp_path / "x.desktop"
    runner = FakeRunner(returncode=1, stdout=f"{path} is owned by kde-gtk-config 1-1\n")
    assert Pacman(runner=runner).owners([path]) == {path: "kde-gtk-config"}


def test_owners_chunks_large_batches(tmp_path):
    paths = [tmp_path / f"{index:04d}.desktop" for index in range(513)]
    runner = FakeRunner(returncode=1)
    Pacman(runner=runner).owners(paths)

    assert [len(call) - 3 for call in runner.calls] == [256, 256, 1]
    assert all(call[:3] == ["pacman", "-Qo", "--"] for call in runner.calls)


def test_owners_deduplicates_paths_and_normalises_them(tmp_path):
    path = tmp_path / "x.desktop"
    runner = FakeRunner(returncode=1, stdout=f"{path} is owned by dolphin 1\n")
    result = Pacman(runner=runner).owners([path, path, tmp_path / "." / "x.desktop"])

    assert result == {path: "dolphin"}
    assert len(runner.calls) == 1
    assert runner.calls[0].count(str(path)) == 1


def test_owners_handles_a_path_with_spaces(tmp_path):
    path = tmp_path / "my apps" / "foo bar.desktop"
    runner = FakeRunner(stdout=f"{path} is owned by some-package 1.0-1\n")
    assert Pacman(runner=runner).owners([path]) == {path: "some-package"}


def test_owners_forces_the_c_locale(tmp_path):
    runner = FakeRunner(returncode=1)
    Pacman(runner=runner).owners([tmp_path / "x.desktop"])
    assert runner.kwargs[0]["env"]["LC_ALL"] == "C"


def test_owners_empty_input_never_calls_pacman():
    runner = FakeRunner()
    assert Pacman(runner=runner).owners([]) == {}
    assert runner.calls == []


def test_owner_is_a_wrapper_over_owners(tmp_path):
    path = tmp_path / "x.desktop"
    runner = FakeRunner(stdout=f"{path} is owned by dolphin 1\n")
    assert Pacman(runner=runner).owner(path) == "dolphin"
    assert runner.calls[0] == ["pacman", "-Qo", "--", str(path)]


def test_install_argv_is_explicit_and_cannot_inject_options():
    argv = Pacman(runner=FakeRunner()).install_argv(["dolphin"])
    assert argv == [
        "pacman",
        "-S",
        "--needed",
        "--noconfirm",
        "--noprogressbar",
        "--color=never",
        "--",
        "dolphin",
    ]


def test_remove_argv_is_explicit_and_cannot_inject_options():
    argv = Pacman(runner=FakeRunner()).remove_argv(["dolphin"])
    assert argv == [
        "pacman",
        "-Rns",
        "--noconfirm",
        "--noprogressbar",
        "--color=never",
        "--",
        "dolphin",
    ]


def test_is_available_uses_the_injected_lookup():
    assert Pacman(runner=FakeRunner(), which=lambda _name: "/usr/bin/pacman").is_available()
    assert not Pacman(runner=FakeRunner(), which=lambda _name: None).is_available()


def test_timeout_becomes_a_package_manager_error():
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("pacman", 120)

    with pytest.raises(PackageManagerError, match="timed out"):
        Pacman(runner=timeout).installed(["bash"])


def test_missing_binary_becomes_a_package_manager_error():
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("pacman")

    with pytest.raises(PackageManagerError, match="pacman"):
        Pacman(runner=missing).installed(["bash"])


def test_orphans_are_returned_only_on_success():
    assert Pacman(runner=FakeRunner(stdout="a b\n")).orphans() == ("a", "b")
    assert Pacman(runner=FakeRunner(returncode=1)).orphans() == ()


def test_groups_are_read_in_two_calls_and_cached():
    runner = FakeRunner(
        responses=[
            (0, "plasma\ngnome\n", ""),
            (0, "plasma sddm-kcm\nplasma plasma-desktop\ngnome gdm\n", ""),
        ]
    )
    pacman = Pacman(runner=runner)

    assert pacman.groups() == {
        "plasma": ("sddm-kcm", "plasma-desktop"),
        "gnome": ("gdm",),
    }
    assert pacman.groups() == {
        "plasma": ("sddm-kcm", "plasma-desktop"),
        "gnome": ("gdm",),
    }
    assert len(runner.calls) == 2
    assert runner.calls[1][:3] == ["pacman", "-Sg", "plasma"]


def test_group_query_failure_is_a_package_manager_error():
    with pytest.raises(PackageManagerError, match="could not lock"):
        Pacman(runner=FakeRunner(returncode=1, stderr="error: could not lock database\n")).groups()


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1.0 KiB"),
        (1024 * 1024, "1.0 MiB"),
        (1024**3, "1.0 GiB"),
    ],
)
def test_human_bytes(size, expected):
    assert human_bytes(size) == expected
