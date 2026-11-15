"""The GUI console script must stay importable without the optional PySide6."""

from __future__ import annotations

import builtins
import json
import tomllib
from pathlib import Path

from deswitch.gui import __main__ as gui_main
from deswitch.helper import __main__ as helper_main


def test_missing_pyside6_prints_the_package_hint(monkeypatch, capsys):
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == "PySide6" or name.startswith("PySide6."):
            raise ImportError("blocked for the test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    assert gui_main.main([]) == 1
    assert "pyside6" in capsys.readouterr().err.lower()


def test_console_script_points_at_the_qt_free_wrapper():
    root = Path(__file__).resolve().parent.parent
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["scripts"]["deswitch-gui"] == "deswitch.gui.__main__:main"


def test_helper_refuses_a_non_root_invocation(monkeypatch, capsys):
    monkeypatch.setattr(helper_main.os, "geteuid", lambda: 1000)

    assert helper_main.main(["apply"]) == 2
    event = json.loads(capsys.readouterr().out.strip())
    assert event["event"] == "error"
    assert event["code"] == "not_root"
