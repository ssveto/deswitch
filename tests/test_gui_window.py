"""Widget wiring tests with fake processes.

The real CLI/helper are replaced by signal-emitting fakes, so these tests never
start pacman, pkexec or a network connection. PySide6 is optional; skip when it
is not installed.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtGui import QCloseEvent  # noqa: E402
from PySide6.QtWidgets import QMessageBox  # noqa: E402

from deswitch.core.events import Event, Progress  # noqa: E402
from deswitch.gui import window as gui  # noqa: E402

PLAN = {
    "plan_version": 1,
    "profile": "kde",
    "tier": "core",
    "packages": ["plasma-desktop", "dolphin"],
    "previously_present": [],
    "excluded": [],
    "download_bytes": 1024,
    "snapshot": {"requested": False, "tool": None, "config": None},
    "display_manager": {"existing": "gdm", "enable": None, "action": "keep", "reason": ""},
    "warnings": [],
}

STATUS = {
    "version": 1,
    "profiles": [
        {
            "id": "kde",
            "name": "KDE Plasma",
            "desktop_token": "KDE",
            "session": True,
            "installed": True,
            "status": "complete",
            "tier": "recommended",
            "added": 2,
            "drift": [],
        }
    ],
}

REMOVAL = {
    "version": 1,
    "profile": "kde",
    "tier": "core",
    "status": "complete",
    "packages": ["plasma-desktop", "dolphin"],
    "shared": [],
    "orphans": [],
}

APPS_REPORT = {
    "version": 1,
    "dry_run": True,
    "counts": {"write": 2, "remove": 0, "skip": 0, "conflict": 0},
    "changes": [
        {"kind": "override", "name": "dolphin.desktop", "action": "write", "reason": ""}
    ],
    "refresh": {"ok": True, "missing": False},
}


class FakeCli(QObject):
    completed = Signal(object, int)
    failed = Signal(str)

    responder = staticmethod(lambda _argv: ({"version": 1, "profiles": []}, 0))
    started: list[FakeCli] = []

    def __init__(self, argv, parent=None):
        super().__init__(parent)
        self.argv = list(argv)
        self.running = True
        self.cancelled = False
        FakeCli.started.append(self)

    def start(self) -> bool:
        payload, code = FakeCli.responder(self.argv)
        self.running = False
        self.completed.emit(payload, code)
        return True

    def cancel(self) -> None:
        self.cancelled = True
        self.running = False

    def is_running(self) -> bool:
        return self.running


class FakeHelper(QObject):
    event = Signal(object)
    progress = Signal(object)
    finished = Signal(object)
    failed = Signal(str)
    stderr_line = Signal(str)

    started: list[FakeHelper] = []

    def __init__(self, argv, payload, parent=None):
        super().__init__(parent)
        self.argv = list(argv)
        self.payload = dict(payload)
        self.progress_state = Progress()
        self.running = True
        self.cancelled = False
        FakeHelper.started.append(self)

    def start(self) -> bool:
        return True

    def cancel(self) -> None:
        self.cancelled = True
        self.progress_state.errors.append("cancelled")
        self.finish()

    def finish(self) -> None:
        self.running = False
        self.finished.emit(self.progress_state)

    def is_running(self) -> bool:
        return self.running


@pytest.fixture
def window(qt_app, monkeypatch):
    monkeypatch.setattr(gui, "CliProcess", FakeCli)
    monkeypatch.setattr(gui, "HelperProcess", FakeHelper)
    monkeypatch.setattr(gui.commands, "pkexec_available", lambda: True)
    FakeCli.responder = staticmethod(lambda _argv: (STATUS, 0))
    FakeCli.started.clear()
    FakeHelper.started.clear()
    result = gui.MainWindow(autostart=False)
    yield result
    result.hide()
    result.deleteLater()


def confirm_yes(monkeypatch):
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)


def confirm_no(monkeypatch):
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args, **kwargs: QMessageBox.No)


def test_the_window_lists_the_bundled_profiles(window):
    labels = [window.profile_box.itemText(index) for index in range(window.profile_box.count())]
    assert len(labels) == 4
    assert any("KDE Plasma" in label for label in labels)
    assert all("installed" not in label for label in labels)


def test_status_fills_the_remove_tab_and_marks_installed_profiles(window):
    window._status_ready(STATUS, 0)

    assert window.remove_box.count() == 1
    assert window.remove_box.currentData() == "kde"
    labels = [window.profile_box.itemText(i) for i in range(window.profile_box.count())]
    assert "KDE Plasma (kde) - installed" in labels
    assert "1 installed" in window.statusBar().currentMessage()


def test_a_plan_enables_install_and_shows_the_snapshot_choice(window):
    window.tier_box.setCurrentText("core")
    FakeCli.responder = staticmethod(lambda _argv: (PLAN, 0))

    window.resolve_plan()

    assert window.plan_doc == PLAN
    assert window.apply_button.isEnabled() is True
    assert window.snapshot_box.isEnabled() is False


def test_apply_runs_the_helper_with_the_plan_and_streams_progress(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()

    helper = FakeHelper.started[-1]
    assert helper.payload["profile"] == "kde"
    assert "apply" in helper.argv
    assert window.apply_button.isEnabled() is False
    assert window.install_progress.cancel_button.isEnabled() is True

    helper.progress_state.apply(Event("phase", {"name": "install", "state": "start", "total": 2}))
    helper.progress_state.apply(Event("pkg", {"name": "dolphin", "current": 1, "total": 2}))
    helper.progress.emit(helper.progress_state)

    assert window.install_progress.bar.value() == 50
    assert "Install 1/2 dolphin" in window.install_progress.phase.text()

    helper.progress_state.apply(Event("done", {"exit": 0}))
    helper.finish()

    assert window.install_progress.bar.value() == 100
    assert window.install_progress.phase.text() == "Finished"
    assert window.install_progress.cancel_button.isEnabled() is False
    assert window.apply_button.isEnabled() is True
    assert helper not in window._processes


def test_a_failed_helper_is_not_reported_as_success(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()

    helper = FakeHelper.started[-1]
    helper.progress_state.apply(Event("error", {"code": "pacman_failed", "detail": "boom"}))
    helper.finish()

    assert window.install_progress.bar.value() == 0
    assert "pacman_failed" in window.install_progress.phase.text()


def test_cancel_asks_the_helper_to_stop(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()

    window.cancel_install()

    helper = FakeHelper.started[-1]
    assert helper.cancelled is True
    assert "cancellation requested" in window.install_progress.log.toPlainText()
    assert window.install_progress.cancel_button.isEnabled() is False


def test_cancel_refused_leaves_the_helper_running(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()
    helper = FakeHelper.started[-1]

    confirm_no(monkeypatch)
    window.cancel_install()

    assert helper.cancelled is False
    assert helper.is_running() is True


def test_closing_with_a_running_helper_asks_and_cancels(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()
    helper = FakeHelper.started[-1]

    event = QCloseEvent()
    window.closeEvent(event)

    assert event.isAccepted() is True
    assert helper.cancelled is True


def test_closing_can_be_refused_while_a_helper_runs(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()
    helper = FakeHelper.started[-1]

    confirm_no(monkeypatch)
    event = QCloseEvent()
    window.closeEvent(event)

    assert event.isAccepted() is False
    assert helper.cancelled is False


def test_removal_preview_enables_remove_and_uses_a_minimal_payload(window, monkeypatch):
    FakeCli.responder = staticmethod(lambda _argv: (REMOVAL, 0))
    window.remove_box.addItem("KDE Plasma (kde)", "kde")

    window.preview_removal()

    assert window.removal_list.count() == 2
    assert window.remove_button.isEnabled() is True

    confirm_yes(monkeypatch)
    window.remove_profile()

    helper = FakeHelper.started[-1]
    assert helper.argv[-1] == "remove"
    assert helper.payload == {
        "plan_version": 1,
        "profile": "kde",
        "packages": ["plasma-desktop", "dolphin"],
    }


def test_apps_sync_uses_json_and_shows_the_report(window):
    FakeCli.responder = staticmethod(lambda _argv: (APPS_REPORT, 0))

    window.run_apps(dry_run=True)

    assert FakeCli.started[-1].argv[-2:] == ["--dry-run", "--json"]
    assert "write    override dolphin.desktop" in window.apps_changes.toPlainText()


def test_apps_undo_is_a_separate_entry_point(window):
    FakeCli.responder = staticmethod(lambda _argv: ({"version": 1, "counts": {}}, 0))

    window.run_apps_undo()

    assert FakeCli.started[-1].argv[-2:] == ["undo", "--json"]


def test_changing_plan_options_invalidates_the_resolved_plan(window):
    window._plan_ready(PLAN, 0)
    assert window.apply_button.isEnabled() is True

    window.tier_box.setCurrentText("full")

    assert window.plan_doc is None
    assert window.apply_button.isEnabled() is False


def test_a_status_refresh_keeps_the_resolved_plan(window):
    window._plan_ready(PLAN, 0)

    window._status_ready(STATUS, 0)

    assert window.plan_doc == PLAN
    assert window.apply_button.isEnabled() is True
