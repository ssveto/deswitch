"""Shared test isolation.

The project rule is that no test touches pacman, the real user's XDG paths, or
``/var/lib``. The autouse fixtures below enforce the parts that are easy to
forget: ``HOME`` and every XDG directory point into ``tmp_path``, and any
subprocess or network call fails loudly unless the test injects a fake.
"""

from __future__ import annotations

import os
import socket
import subprocess

import pytest

from deswitch.core import probe


@pytest.fixture(autouse=True)
def isolated_xdg(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(home / ".local" / "state"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(home / "share"))
    return home


@pytest.fixture(autouse=True)
def no_real_subprocess(monkeypatch, request):
    if request.node.get_closest_marker("integration") or request.node.get_closest_marker("network"):
        return

    def forbidden(*_args, **_kwargs):
        raise AssertionError("test tried to start a real subprocess")

    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)


@pytest.fixture(scope="session")
def qt_app():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


@pytest.fixture(autouse=True)
def no_real_refresh(monkeypatch):
    calls: list = []

    def fake_refresh(directory):
        calls.append(directory)
        return True

    monkeypatch.setattr(probe, "refresh_database", fake_refresh)
    return calls


@pytest.fixture(autouse=True)
def no_network(monkeypatch, request):
    if request.node.get_closest_marker("network"):
        return

    def forbidden(*_args, **_kwargs):
        raise AssertionError("test tried to open a network connection")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
