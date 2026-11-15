from __future__ import annotations

from deswitch import commands


def test_the_packaged_scripts_are_preferred(monkeypatch):
    monkeypatch.setattr(commands.shutil, "which", lambda name: f"/usr/bin/{name}")

    assert commands.cli_argv("status", "--json") == [
        "/usr/bin/deswitch",
        "status",
        "--json",
    ]
    assert commands.helper_argv("apply", "--no-snapshot") == [
        "pkexec",
        "/usr/bin/deswitch-helper",
        "apply",
        "--no-snapshot",
    ]
    assert commands.pkexec_available() is True


def test_a_development_checkout_falls_back_to_the_module_form(monkeypatch):
    monkeypatch.setattr(commands.shutil, "which", lambda _name: None)

    assert commands.cli_argv("plan", "kde") == [
        commands.sys.executable,
        "-m",
        "deswitch",
        "plan",
        "kde",
    ]
    assert commands.helper_argv("remove") == [
        "pkexec",
        commands.sys.executable,
        "-m",
        "deswitch.helper",
        "remove",
    ]
    assert commands.pkexec_available() is False
