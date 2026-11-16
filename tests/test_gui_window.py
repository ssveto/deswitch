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
from PySide6.QtWidgets import QLabel, QMessageBox, QPushButton  # noqa: E402

from deswitch.core.events import Event, Progress  # noqa: E402
from deswitch.gui import window as gui  # noqa: E402

SYSTEM = {
    "version": 1,
    "os": {
        "id": "endeavouros",
        "name": "EndeavourOS",
        "family": ["endeavouros", "arch"],
        "arch": True,
    },
    "user": "sveto",
    "host": "thinkpad",
    "kernel": "6.17.7-arch1",
    "current_desktop": "KDE",
    "display_manager": "sddm",
    "display_manager_broken": False,
    "root_fs": "btrfs",
    "snapshot_tools": ["snapper"],
    "polkit_agent": "polkit-kde",
    "launchers": [],
    "sessions": {},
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
            "added": 16,
            "drift": [],
            "installed_at": "2026-11-14T20:00:00Z",
        },
        {
            "id": "gnome",
            "name": "GNOME",
            "desktop_token": "GNOME",
            "session": True,
            "installed": True,
            "status": "complete",
            "tier": "core",
            "added": 42,
            "drift": ["nautilus"],
            "installed_at": "2026-11-12T20:00:00Z",
        },
        {
            "id": "hyprland",
            "name": "Hyprland",
            "desktop_token": "Hyprland",
            "session": False,
            "installed": False,
        },
        {
            "id": "niri",
            "name": "niri",
            "desktop_token": "niri",
            "session": False,
            "installed": False,
        },
    ],
}

PLAN = {
    "plan_version": 1,
    "profile": "hyprland",
    "tier": "recommended",
    "packages": ["hyprland", "hyprpolkitagent"],
    "previously_present": [],
    "excluded": [],
    "download_bytes": 1024,
    "snapshot": {"requested": False, "tool": None, "config": None},
    "display_manager": {"existing": "sddm", "enable": None, "action": "keep", "reason": ""},
    "warnings": ["hyprpolkitagent will be installed for authentication"],
}

REMOVAL = {
    "version": 1,
    "profile": "gnome",
    "tier": "core",
    "status": "complete",
    "packages": ["gnome-shell", "nautilus"],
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
    for dialog in (result._apps_dialog, result._removal_dialog):
        if dialog is not None:
            dialog.hide()
            dialog.deleteLater()
    result.hide()
    result.deleteLater()


def confirm_yes(monkeypatch):
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args, **kwargs: QMessageBox.Yes)


def confirm_no(monkeypatch):
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args, **kwargs: QMessageBox.No)


def delete_buttons(window) -> list[QPushButton]:
    return [b for b in window.findChildren(QPushButton) if b.text() == "Delete"]


def test_the_window_offers_the_bundled_profiles(window):
    assert set(window.decks) == {
        "kde",
        "gnome",
        "hyprland",
        "niri",
        "xfce",
        "lxqt",
        "cinnamon",
        "sway",
    }
    assert window.decks["kde"].name_label.text() == "KDE Plasma"
    assert window.decks["hyprland"].meta_label.text() == "recommended tier"
    assert window.review_body.isHidden() is True


def test_the_header_is_built_from_detect_json(window):
    window._system_ready(SYSTEM, 0)

    assert window.header_distro.text() == "EndeavourOS"
    assert "Arch family" in window.header_meta.text()
    assert "6.17.7" in window.header_meta.text()
    assert "btrfs with snapper" in window.header_meta.text()
    assert window.facts_user.text() == "sveto on thinkpad"
    assert "KDE session" in window.facts_session.text()
    assert "sddm login" in window.facts_session.text()
    assert "pkexec ready" in window.facts_auth.text()


def test_status_builds_the_installed_rows_and_marks_the_current_session(window):
    window._system_ready(SYSTEM, 0)
    window._status_ready(STATUS, 0)

    assert window.installed_count.text() == "2"
    assert window.installed_hint.isVisible() is False
    buttons = delete_buttons(window)
    assert len(buttons) == 2
    assert buttons[0].isEnabled() is False
    assert buttons[1].isEnabled() is True
    chips = [label.text() for label in window.findChildren(QLabel)]
    assert "· Current session" in chips
    hypr = window.decks["hyprland"]
    assert hypr.meta_label.text() == "recommended tier"


def test_installed_rows_report_drift(window):
    window._status_ready(STATUS, 0)

    texts = [label.text() for label in window.findChildren(QLabel)]
    assert "1 package missing" in texts
    assert any(text.startswith("16 packages · installed") for text in texts)


def test_removing_the_running_session_is_refused(window):
    window._system_ready(SYSTEM, 0)
    window._status_ready(STATUS, 0)
    FakeCli.started.clear()

    window.open_removal("kde")

    assert FakeCli.started == []
    assert "running" in window.footer_status.text()


def test_selection_resolves_a_plan_and_enables_install(window):
    FakeCli.responder = staticmethod(lambda _argv: (PLAN, 0))

    window.select_profile("hyprland")

    assert window.plan_doc == PLAN
    assert window.apply_button.isEnabled() is True
    assert window.review_body.isHidden() is False
    assert window.review_hint.isHidden() is True
    assert window.decks["hyprland"].isChecked() is True
    assert window.review_title.text() == "Install Hyprland"
    assert "recommended tier" in window.review_sub.text()
    assert "2 packages" in window.review_sub.text()
    assert FakeCli.started[-1].argv[-1] == "--json"


def test_a_tier_change_re_resolves_with_the_new_tier(window):
    FakeCli.responder = staticmethod(
        lambda argv: ({**PLAN, "tier": argv[argv.index("--tier") + 1]}, 0)
    )
    window.select_profile("hyprland")
    FakeCli.started.clear()

    window.select_tier("full")

    assert window.tier == "full"
    assert window.available_count.text() == "full tier"
    assert "full" in FakeCli.started[-1].argv
    assert window.plan_doc is not None
    assert window.plan_doc["tier"] == "full"
    assert window.apply_button.isEnabled() is True


def test_a_plan_with_warnings_shows_them_as_warning_text(window):
    FakeCli.responder = staticmethod(lambda _argv: (PLAN, 0))
    window.select_profile("hyprland")

    warnings = [label for label in window.findChildren(QLabel) if label.objectName() == "fieldWarn"]
    assert any("hyprpolkitagent" in label.text() for label in warnings)


def test_a_failed_plan_reports_the_error_and_keeps_install_off(window):
    window._plan_failed("pacman: target not found")

    assert window.apply_button.isEnabled() is False
    assert "pacman: target not found" in window.footer_status.text()


def test_apply_runs_the_helper_with_the_plan_and_streams_progress(window, monkeypatch):
    confirm_yes(monkeypatch)
    window.plan_doc = PLAN
    window.apply_plan()

    helper = FakeHelper.started[-1]
    assert helper.payload["profile"] == "hyprland"
    assert "apply" in helper.argv
    assert window.apply_button.isEnabled() is False
    assert window.install_progress.isHidden() is False
    assert window.install_progress.cancel_button.isEnabled() is True

    helper.progress_state.apply(Event("phase", {"name": "install", "state": "start", "total": 2}))
    helper.progress_state.apply(Event("pkg", {"name": "dolphin", "current": 1, "total": 2}))
    helper.progress.emit(helper.progress_state)

    assert window.install_progress.bar.value() == 50
    assert "Install 1/2 dolphin" in window.install_progress.phase.text()

    helper.progress_state.apply(Event("done", {"exit": 0}))
    FakeCli.responder = staticmethod(lambda _argv: (STATUS, 0))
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


def test_removal_preview_fills_the_dialog_and_uses_a_minimal_payload(window, monkeypatch):
    FakeCli.responder = staticmethod(lambda _argv: (REMOVAL, 0))

    window.open_removal("gnome")

    dialog = window._removal_dialog
    assert dialog is not None
    assert dialog.packages.count() == 2
    assert dialog.remove_button.isEnabled() is True

    confirm_yes(monkeypatch)
    window.remove_profile(dialog)

    helper = FakeHelper.started[-1]
    assert helper.argv[-1] == "remove"
    assert helper.payload == {
        "plan_version": 1,
        "profile": "gnome",
        "packages": ["gnome-shell", "nautilus"],
    }
    assert dialog.progress.isHidden() is False


def test_removal_preview_failure_disables_the_button(window):
    FakeCli.responder = staticmethod(lambda _argv: (None, 0))

    window.open_removal("gnome")

    dialog = window._removal_dialog
    assert dialog is not None
    assert dialog.remove_button.isEnabled() is False
    assert "unexpected document" in window.footer_status.text()


def test_apps_dialog_sync_uses_json_and_shows_the_report(window):
    FakeCli.responder = staticmethod(lambda _argv: (APPS_REPORT, 0))

    window.open_apps()
    window.run_apps(dry_run=True)

    assert FakeCli.started[-1].argv[-2:] == ["--dry-run", "--json"]
    dialog = window._apps_dialog
    assert "write    override dolphin.desktop" in dialog.changes.toPlainText()


def test_apps_undo_is_a_separate_entry_point(window):
    FakeCli.responder = staticmethod(lambda _argv: ({"version": 1, "counts": {}}, 0))

    window.run_apps_undo()

    assert FakeCli.started[-1].argv[-2:] == ["undo", "--json"]


def test_the_footer_has_no_probe_action(window):
    texts = [button.text() for button in window.findChildren(QPushButton)]
    assert "Probe launchers" not in texts
    assert window.sync_link.text() == "Sync app visibility"


def test_searching_for_a_profile_name_is_tolerated(window):
    window.select_profile("does-not-exist")
    assert window.selected is None


def test_clicking_a_deck_selects_it_and_resolves(window):
    FakeCli.responder = staticmethod(lambda _argv: (PLAN, 0))

    window.decks["hyprland"].click()

    assert window.selected == "hyprland"
    assert window.decks["hyprland"].isChecked() is True
    assert any("plan" in process.argv for process in FakeCli.started)


def test_a_stale_plan_response_is_ignored(window):
    FakeCli.responder = staticmethod(lambda _argv: (PLAN, 0))
    window.select_profile("hyprland")

    window._plan_ready({**PLAN, "tier": "core"}, 0)

    assert window.plan_doc == PLAN
    assert "recommended tier" in window.review_sub.text()
