import subprocess

import pytest

from deswitch.core.pkg.apt import Apt
from deswitch.core.pkg.base import PackageManagerError, Resolved
from fakes import FakeRunner


def test_installed_reads_the_status_column_and_strips_arch_qualifiers():
    runner = FakeRunner(
        stdout=(
            "bash ii \n"
            "libc6:amd64 ii \n"
            "removed-pkg rc \n"
            "unknown-pkg un \n"
        )
    )
    apt = Apt(runner=runner)

    assert apt.installed(["bash", "libc6", "removed-pkg", "unknown-pkg"]) == frozenset(
        {"bash", "libc6"}
    )
    assert runner.calls[0][:2] == ["dpkg-query", "--show"]
    assert runner.calls[0][-4:] == ["bash", "libc6", "removed-pkg", "unknown-pkg"]


def test_installed_treats_an_unknown_name_as_a_normal_answer():
    runner = FakeRunner(returncode=1, stdout="bash ii \n")
    assert Apt(runner=runner).installed(["bash", "nosuchpkg"]) == frozenset({"bash"})


def test_installed_fails_closed_on_a_real_error():
    runner = FakeRunner(returncode=2, stderr="dpkg-query: error: database is locked\n")
    with pytest.raises(PackageManagerError, match="database is locked"):
        Apt(runner=runner).installed(["bash"])


def test_installed_empty_input_never_calls_dpkg():
    runner = FakeRunner()
    assert Apt(runner=runner).installed([]) == frozenset()
    assert runner.calls == []


def test_every_call_forces_a_stable_locale_and_closed_stdin():
    runner = FakeRunner()
    Apt(runner=runner).installed(["bash"])

    kwargs = runner.kwargs[0]
    assert kwargs["env"]["LC_ALL"] == "C"
    assert kwargs["env"]["LANG"] == "C"
    assert kwargs["env"]["DEBIAN_FRONTEND"] == "noninteractive"
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == 120


def test_resolve_parses_inst_lines_and_download_size():
    runner = FakeRunner(
        stdout=(
            "Reading package lists...\n"
            "The following NEW packages will be installed:\n"
            "  dolphin libkf6coreaddons\n"
            "Need to get 1,234 kB of archives.\n"
            "Inst dolphin (25.08.1-1 Debian:stable [amd64])\n"
            "Inst libkf6coreaddons (6.9.0-1 Debian:stable [amd64])\n"
            "Conf dolphin (25.08.1-1 Debian:stable [amd64])\n"
        )
    )
    result = Apt(runner=runner).resolve(["dolphin"])

    assert result == Resolved(
        packages=("dolphin", "libkf6coreaddons"), download_bytes=1_234_000
    )
    assert runner.calls[0] == [
        "apt-get",
        "--simulate",
        "--no-install-recommends",
        "install",
        "dolphin",
    ]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Need to get 512 B of archives.", 512),
        ("Need to get 1.5 MB of archives.", 1_500_000),
        ("Need to get 2.0 GB of archives.", 2_000_000_000),
        ("0 upgraded, 0 newly installed", 0),
    ],
)
def test_download_size_parsing(line, expected):
    runner = FakeRunner(stdout=f"{line}\n")
    assert Apt(runner=runner).resolve(["x"]).download_bytes == expected


def test_resolve_falls_back_to_print_uris_when_simulate_omits_the_size():
    runner = FakeRunner(
        responses=[
            (0, "Inst sway (1.10.1-2 Debian:stable [amd64])\n", ""),
            (
                0,
                "'http://deb.debian.org/sway_1_amd64.deb' sway_1_amd64.deb 12345 MD5Sum:abc\n"
                "'http://deb.debian.org/lib.deb' lib.deb 1000 MD5Sum:def\n",
                "",
            ),
        ]
    )
    result = Apt(runner=runner).resolve(["sway"])

    assert result.packages == ("sway",)
    assert result.download_bytes == 13_345
    assert runner.calls[1][:5] == [
        "apt-get",
        "--print-uris",
        "--yes",
        "--no-install-recommends",
        "install",
    ]


def test_resolve_does_not_ask_for_uris_when_simulate_reported_a_size():
    runner = FakeRunner(
        stdout=(
            "Inst sway (1 Debian:stable [amd64])\n"
            "Need to get 1,000 kB of archives.\n"
        )
    )
    result = Apt(runner=runner).resolve(["sway"])

    assert result.download_bytes == 1_000_000
    assert len(runner.calls) == 1


def test_resolve_keeps_valid_results_when_one_name_is_unknown():
    runner = FakeRunner(
        responses=[
            (100, "", "E: Unable to locate package nosuchpkg\n"),
            (0, "Inst dolphin (1 Debian:stable [amd64])\n", ""),
        ]
    )
    result = Apt(runner=runner).resolve(["dolphin", "nosuchpkg"])

    assert result.packages == ("dolphin",)
    assert result.unknown == ("nosuchpkg",)
    assert result.error is None
    assert runner.calls[1][-1] == "dolphin"


def test_resolve_all_unknown_does_not_retry():
    runner = FakeRunner(returncode=100, stderr="E: Unable to locate package nosuchpkg\n")
    result = Apt(runner=runner).resolve(["nosuchpkg"])

    assert result.packages == ()
    assert result.unknown == ("nosuchpkg",)
    assert result.error is not None
    assert len(runner.calls) == 1


def test_resolve_reports_a_dependency_error_without_inventing_unknown_names():
    detail = "E: Unable to correct problems, you have held broken packages.\n"
    runner = FakeRunner(returncode=100, stderr=detail)
    result = Apt(runner=runner).resolve(["dolphin"])

    assert result.packages == ()
    assert result.unknown == ()
    assert detail.strip() in (result.error or "")


def test_resolve_empty_input_never_calls_apt():
    runner = FakeRunner()
    assert Apt(runner=runner).resolve([]) == Resolved()
    assert runner.calls == []


def test_owner_parses_dpkg_output_and_ignores_the_exit_code(tmp_path):
    path = tmp_path / "dolphin.desktop"
    runner = FakeRunner(returncode=1, stdout=f"dolphin: {path}\n")
    assert Apt(runner=runner).owner(path) == "dolphin"
    assert runner.calls[0] == ["dpkg", "-S", str(path)]


def test_owners_takes_the_first_package_and_strips_an_arch_qualifier(tmp_path):
    path = tmp_path / "x.desktop"
    runner = FakeRunner(stdout=f"libkf6coreaddons:amd64, dolphin: {path}\n")
    assert Apt(runner=runner).owners([path]) == {path: "libkf6coreaddons"}


def test_owners_mixes_owned_and_unowned_paths_in_one_call(tmp_path):
    owned = tmp_path / "a.desktop"
    unowned = tmp_path / "b.desktop"
    runner = FakeRunner(
        returncode=1,
        stdout=f"dolphin: {owned}\n",
        stderr=f"dpkg-query: no path found matching pattern {unowned}\n",
    )

    result = Apt(runner=runner).owners([owned, unowned])

    assert result == {owned: "dolphin"}
    assert len(runner.calls) == 1
    assert runner.calls[0] == ["dpkg", "-S", str(owned), str(unowned)]


def test_owners_chunks_large_batches(tmp_path):
    paths = [tmp_path / f"{index:04d}.desktop" for index in range(513)]
    runner = FakeRunner(returncode=1)
    Apt(runner=runner).owners(paths)

    assert [len(call) - 2 for call in runner.calls] == [256, 256, 1]
    assert all(call[:2] == ["dpkg", "-S"] for call in runner.calls)


def test_owners_deduplicates_and_normalises_paths(tmp_path):
    path = tmp_path / "x.desktop"
    runner = FakeRunner(stdout=f"dolphin: {path}\n")
    result = Apt(runner=runner).owners([path, path, tmp_path / "." / "x.desktop"])

    assert result == {path: "dolphin"}
    assert len(runner.calls) == 1


def test_owners_handles_a_path_with_spaces(tmp_path):
    path = tmp_path / "my apps" / "foo bar.desktop"
    runner = FakeRunner(stdout=f"some-package: {path}\n")
    assert Apt(runner=runner).owners([path]) == {path: "some-package"}


def test_owners_empty_input_never_calls_dpkg():
    runner = FakeRunner()
    assert Apt(runner=runner).owners([]) == {}
    assert runner.calls == []


def test_debian_has_no_groups():
    assert Apt(runner=FakeRunner()).groups() == {}


def test_install_argv_is_explicit_and_non_interactive():
    argv = Apt(runner=FakeRunner()).install_argv(["dolphin"])
    assert argv[:5] == ["apt-get", "install", "-y", "--no-install-recommends", "-o"]
    assert "Dpkg::Options::=--force-confdef" in argv
    assert "Dpkg::Options::=--force-confold" in argv
    assert "Dpkg::Use-Pty=0" in argv
    assert argv[-1] == "dolphin"


def test_remove_argv_purges_exactly_the_recorded_packages():
    argv = Apt(runner=FakeRunner()).remove_argv(["dolphin", "kate"])
    assert argv[:3] == ["apt-get", "purge", "-y"]
    assert argv[-2:] == ["dolphin", "kate"]


def test_is_available_uses_the_injected_lookup():
    assert Apt(runner=FakeRunner(), which=lambda _name: "/usr/bin/apt-get").is_available()
    assert not Apt(runner=FakeRunner(), which=lambda _name: None).is_available()


def test_timeout_becomes_a_package_manager_error():
    def timeout(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("apt-get", 120)

    with pytest.raises(PackageManagerError, match="timed out"):
        Apt(runner=timeout).installed(["bash"])


def test_missing_binary_becomes_a_package_manager_error():
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("dpkg-query")

    with pytest.raises(PackageManagerError, match="dpkg-query"):
        Apt(runner=missing).installed(["bash"])


def test_orphans_are_parsed_from_autoremove_simulation():
    runner = FakeRunner(
        stdout="Remv libkf6coreaddons [6.9.0-1]\nPurg old-config [1.0]\n",
    )
    assert Apt(runner=runner).orphans() == ("libkf6coreaddons", "old-config")
    assert Apt(runner=FakeRunner(returncode=100)).orphans() == ()
