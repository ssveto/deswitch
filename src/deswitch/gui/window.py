"""The main window: plan, confirm, apply, remove, refresh app visibility.

The window owns no policy. Plans and removal previews come from the CLI as JSON,
privileged work runs in ``pkexec deswitch-helper`` under a ``QProcess``, and all
presentation logic lives in :mod:`deswitch.gui.present`. Nothing here blocks the
UI thread: even ``status`` is a child process. The one core call made directly is
``load_all()``, which reads a few KiB of bundled TOML to populate the profile
list before the first subprocess returns.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from deswitch import commands
from deswitch.core.events import Event, Progress
from deswitch.core.pkg import human_bytes
from deswitch.core.profiles import DEFAULT_TIER, TIERS, Profile, ProfileError, load_all
from deswitch.gui import present
from deswitch.gui.process import CliProcess, HelperProcess


def _value_label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


def _clear_form(layout: QFormLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


class RowPanel(QGroupBox):
    """A read-only key/value panel rebuilt from a list of rows."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self._form = QFormLayout(self)
        self._form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)

    def show_rows(self, rows: Sequence[tuple[str, str]], empty: str = "Nothing to show.") -> None:
        _clear_form(self._form)
        if not rows:
            self._form.addRow(_value_label(empty))
            return
        for label, value in rows:
            self._form.addRow(QLabel(label), _value_label(value))

    def clear(self) -> None:
        _clear_form(self._form)


class ProgressPanel(QWidget):
    """Phase label, progress bar and the tail of the helper log."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.phase = QLabel("")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.addWidget(self.phase)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)

        layout = QVBoxLayout(self)
        layout.addWidget(self.bar)
        layout.addLayout(buttons)
        layout.addWidget(self.log)

    def reset(self, title: str = "Starting...") -> None:
        self.phase.setText(title)
        self.bar.setValue(0)
        self.log.clear()
        self.cancel_button.setEnabled(True)

    def append(self, line: str) -> None:
        self.log.appendPlainText(line)

    def update_progress(self, progress: Progress) -> None:
        self.bar.setValue(int(progress.percent))
        self.phase.setText(present.describe_progress(progress))

    def finish(self, progress: Progress) -> None:
        self.cancel_button.setEnabled(False)
        if progress.failed:
            self.bar.setValue(0)
        else:
            self.bar.setValue(100)
        self.phase.setText(present.describe_progress(progress))


class MainWindow(QMainWindow):
    def __init__(self, parent: QWidget | None = None, *, autostart: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("deswitch")
        self.resize(820, 720)

        self.profiles: dict[str, Profile] = self._load_profiles()
        self.status_doc: Mapping[str, object] | None = None
        self.plan_doc: Mapping[str, object] | None = None
        self.removal_doc: Mapping[str, object] | None = None
        self._processes: list[CliProcess | HelperProcess] = []

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_install_tab(), "Install")
        self.tabs.addTab(self._build_remove_tab(), "Remove")
        self.tabs.addTab(self._build_apps_tab(), "App visibility")
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage("Checking installed profiles...")

        self._refresh_profiles()
        if autostart:
            self.refresh_status()

    # -- construction ------------------------------------------------------

    @staticmethod
    def _load_profiles() -> dict[str, Profile]:
        try:
            return load_all()
        except ProfileError:
            return {}

    def _build_install_tab(self) -> QWidget:
        page = QWidget()
        self.profile_box = QComboBox()
        self.tier_box = QComboBox()
        self.tier_box.addItems(TIERS)
        self.tier_box.setCurrentText(DEFAULT_TIER)
        self.no_dm_box = QCheckBox("Do not install or enable a display manager")
        self.resolve_button = QPushButton("Resolve plan")
        self.resolve_button.clicked.connect(self.resolve_plan)

        form = QFormLayout()
        form.addRow("Profile", self.profile_box)
        form.addRow("Tier", self.tier_box)
        form.addRow("", self.no_dm_box)
        form.addRow("", self.resolve_button)

        self.plan_panel = RowPanel("Plan", self)
        self.plan_panel.show_rows([], "Resolve a profile to see what would be installed.")

        self.snapshot_box = QCheckBox("Take a pre-install snapshot")
        self.snapshot_box.setEnabled(False)
        self.apply_button = QPushButton("Install")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_plan)
        self.sync_button = QPushButton("Sync app visibility")
        self.sync_button.clicked.connect(lambda: self.run_apps(switch=True))

        self.profile_box.currentIndexChanged.connect(self._invalidate_plan)
        self.tier_box.currentTextChanged.connect(self._invalidate_plan)
        self.no_dm_box.toggled.connect(self._invalidate_plan)

        actions = QHBoxLayout()
        actions.addWidget(self.snapshot_box)
        actions.addStretch(1)
        actions.addWidget(self.sync_button)
        actions.addWidget(self.apply_button)

        self.install_progress = ProgressPanel()
        self.install_progress.cancel_button.clicked.connect(self.cancel_install)

        layout = QVBoxLayout(page)
        layout.addLayout(form)
        layout.addWidget(self.plan_panel)
        layout.addLayout(actions)
        layout.addWidget(self.install_progress, 1)
        return page

    def _build_remove_tab(self) -> QWidget:
        page = QWidget()
        self.remove_box = QComboBox()
        self.remove_preview_button = QPushButton("Preview removal")
        self.remove_preview_button.clicked.connect(self.preview_removal)
        self.remove_refresh_button = QPushButton("Refresh")
        self.remove_refresh_button.clicked.connect(self.refresh_status)

        form = QHBoxLayout()
        form.addWidget(QLabel("Profile"))
        form.addWidget(self.remove_box, 1)
        form.addWidget(self.remove_refresh_button)
        form.addWidget(self.remove_preview_button)

        self.removal_panel = RowPanel("Removal preview", self)
        self.removal_panel.show_rows([], "Installed profiles have nothing to preview yet.")
        self.removal_list = QListWidget()
        self.remove_button = QPushButton("Remove")
        self.remove_button.setEnabled(False)
        self.remove_button.clicked.connect(self.remove_profile)
        self.remove_progress = ProgressPanel()
        self.remove_progress.cancel_button.clicked.connect(self.cancel_remove)

        actions = QHBoxLayout()
        actions.addStretch(1)
        actions.addWidget(self.remove_button)

        layout = QVBoxLayout(page)
        layout.addLayout(form)
        layout.addWidget(self.removal_panel)
        layout.addWidget(self.removal_list, 1)
        layout.addLayout(actions)
        layout.addWidget(self.remove_progress, 1)
        return page

    def _build_apps_tab(self) -> QWidget:
        page = QWidget()
        self.apps_dry_run = QCheckBox("Dry run")
        self.apps_sync_button = QPushButton("Sync")
        self.apps_sync_button.clicked.connect(
            lambda: self.run_apps(dry_run=self.apps_dry_run.isChecked())
        )
        self.apps_undo_button = QPushButton("Undo")
        self.apps_undo_button.clicked.connect(self.run_apps_undo)
        self.apps_panel = RowPanel("Last run", self)
        self.apps_panel.show_rows([], "No app-visibility run yet.")
        self.apps_changes = QPlainTextEdit()
        self.apps_changes.setReadOnly(True)
        self.apps_changes.setMaximumBlockCount(500)

        buttons = QHBoxLayout()
        buttons.addWidget(self.apps_dry_run)
        buttons.addStretch(1)
        buttons.addWidget(self.apps_undo_button)
        buttons.addWidget(self.apps_sync_button)

        layout = QVBoxLayout(page)
        layout.addWidget(QLabel(
            "Writes OnlyShowIn overrides and <desktop>-mimeapps.list. Unprivileged."
        ))
        layout.addLayout(buttons)
        layout.addWidget(self.apps_panel)
        layout.addWidget(self.apps_changes, 1)
        return page

    # -- status ------------------------------------------------------------

    def _refresh_profiles(self) -> None:
        current = self.profile_box.currentData()
        installed_ids: set[object] = set()
        if self.status_doc is not None:
            installed_ids = {row.get("id") for row in present.installed_profiles(self.status_doc)}
        self.profile_box.blockSignals(True)
        try:
            self.profile_box.clear()
            for profile_id in sorted(self.profiles):
                row = {
                    "id": profile_id,
                    "name": self.profiles[profile_id].name,
                    "installed": profile_id in installed_ids,
                }
                self.profile_box.addItem(present.profile_label(row), profile_id)
            if current is not None:
                index = self.profile_box.findData(current)
                if index >= 0:
                    self.profile_box.setCurrentIndex(index)
        finally:
            self.profile_box.blockSignals(False)

    def _invalidate_plan(self) -> None:
        """A resolved plan is only valid for the options it was built from."""
        if self.plan_doc is None:
            return
        self.plan_doc = None
        self.apply_button.setEnabled(False)
        self.snapshot_box.setEnabled(False)
        self.plan_panel.show_rows([], "Plan options changed; resolve again.")

    def refresh_status(self) -> None:
        process = CliProcess(commands.cli_argv("status", "--json"), self)
        process.completed.connect(self._status_ready)
        process.failed.connect(self._background_failed)
        self._track(process)
        process.start()

    def _status_ready(self, payload: object, _code: int) -> None:
        if not isinstance(payload, Mapping):
            self._background_failed("status returned an unexpected document")
            return
        self.status_doc = payload
        self._refresh_profiles()

        current = self.remove_box.currentData()
        self.remove_box.clear()
        installed = present.installed_profiles(payload)
        for row in installed:
            self.remove_box.addItem(present.profile_label(row), row.get("id"))
        if current is not None:
            index = self.remove_box.findData(current)
            if index >= 0:
                self.remove_box.setCurrentIndex(index)
        self.remove_button.setEnabled(False)
        self.statusBar().showMessage(
            f"{len(installed)} installed profile(s)"
            if installed
            else "Nothing installed by deswitch yet"
        )

    def _background_failed(self, message: str) -> None:
        self.statusBar().showMessage(message)

    # -- install -----------------------------------------------------------

    def resolve_plan(self) -> None:
        profile_id = self.profile_box.currentData()
        if not profile_id:
            self.statusBar().showMessage("No profile selected")
            return
        argv = commands.cli_argv(
            "plan", str(profile_id), "--tier", self.tier_box.currentText(), "--json"
        )
        if self.no_dm_box.isChecked():
            argv.append("--no-dm")
        self.plan_doc = None
        self.apply_button.setEnabled(False)
        self.plan_panel.show_rows([("Resolving", f"{profile_id}...")])
        self.statusBar().showMessage(f"Resolving {profile_id}...")
        process = CliProcess(argv, self)
        process.completed.connect(self._plan_ready)
        process.failed.connect(self._plan_failed)
        self._track(process)
        process.start()

    def _plan_ready(self, payload: object, _code: int) -> None:
        if not isinstance(payload, Mapping):
            self._plan_failed("plan returned an unexpected document")
            return
        self.plan_doc = payload
        session = None
        if self.status_doc is not None:
            session = present.session_of(self.status_doc, str(payload.get("profile", "")))
        self.plan_panel.show_rows(present.plan_rows(payload, session=session))
        available = present.snapshot_requested(payload)
        self.snapshot_box.setEnabled(available)
        self.snapshot_box.setChecked(available)
        noop = present.plan_is_noop(payload)
        self.apply_button.setEnabled(not noop and commands.pkexec_available())
        if noop:
            self.statusBar().showMessage("Already satisfied; nothing to do")
        elif not commands.pkexec_available():
            self.statusBar().showMessage("pkexec not found; installation needs polkit")
        else:
            self.statusBar().showMessage("Plan ready")

    def _plan_failed(self, message: str) -> None:
        self.plan_panel.show_rows([("Error", message)])
        self.statusBar().showMessage(message)
        QMessageBox.warning(self, "Cannot build a plan", message)

    def apply_plan(self) -> None:
        if self.plan_doc is None:
            return
        profile = str(self.plan_doc.get("profile", "?"))
        packages = len(self.plan_doc.get("packages") or [])
        download = self.plan_doc.get("download_bytes")
        size = human_bytes(download) if isinstance(download, int) else "unknown"
        if QMessageBox.question(
            self,
            "Install",
            f"Install {packages} packages ({size} download) for {profile}?\n\n"
            "You will be asked for your password to run one privileged transaction.",
        ) != QMessageBox.Yes:
            return

        extra = ["--no-snapshot"] if not self.snapshot_box.isChecked() else []
        process = HelperProcess(commands.helper_argv("apply", *extra), self.plan_doc, self)
        self._wire_helper(process, self.install_progress, self._install_finished)
        self._set_busy(self.install_progress, self.apply_button, self.resolve_button)
        self.install_progress.reset("Waiting for authentication...")
        self.statusBar().showMessage("Installing...")
        self._track(process)
        process.start()

    def _install_finished(self, progress: Progress) -> None:
        self._set_idle(self.apply_button, self.resolve_button)
        if progress.failed:
            self.statusBar().showMessage("Installation failed; see the log")
        else:
            self.statusBar().showMessage("Installation finished; sync app visibility next")
        self.refresh_status()

    def cancel_install(self) -> None:
        if self._confirm_cancel():
            self._cancel_running()
            self.install_progress.append("!! cancellation requested")

    # -- remove ------------------------------------------------------------

    def preview_removal(self) -> None:
        profile_id = self.remove_box.currentData()
        if not profile_id:
            self.statusBar().showMessage("No installed profile selected")
            return
        self.removal_doc = None
        self.remove_button.setEnabled(False)
        self.removal_panel.show_rows([("Resolving", f"{profile_id}...")])
        process = CliProcess(commands.cli_argv("remove", str(profile_id), "--json"), self)
        process.completed.connect(self._removal_ready)
        process.failed.connect(self._removal_failed)
        self._track(process)
        process.start()

    def _removal_ready(self, payload: object, _code: int) -> None:
        if not isinstance(payload, Mapping):
            self._removal_failed("remove returned an unexpected document")
            return
        self.removal_doc = payload
        self.removal_panel.show_rows(present.removal_rows(payload))
        self.removal_list.clear()
        packages = payload.get("packages")
        names = [str(name) for name in packages] if isinstance(packages, list) else []
        self.removal_list.addItems(names)
        self.remove_button.setEnabled(
            bool(names) and commands.pkexec_available() and self._removal_allowed(payload)
        )
        self.statusBar().showMessage("Removal preview ready")

    @staticmethod
    def _removal_allowed(payload: Mapping[str, object]) -> bool:
        status = payload.get("status")
        return status in (None, "complete", "incomplete", "in_progress")

    def _removal_failed(self, message: str) -> None:
        self.removal_panel.show_rows([("Error", message)])
        self.remove_button.setEnabled(False)
        self.statusBar().showMessage(message)
        QMessageBox.warning(self, "Cannot preview removal", message)

    def remove_profile(self) -> None:
        if self.removal_doc is None:
            return
        payload = present.removal_payload(self.removal_doc)
        count = len(payload["packages"])
        profile = str(payload.get("profile", "?"))
        if QMessageBox.question(
            self,
            "Remove",
            f"Remove {count} packages recorded for {profile}?\n\n"
            "Packages another profile relies on are kept.",
        ) != QMessageBox.Yes:
            return

        process = HelperProcess(
            commands.helper_argv("remove"), payload, self
        )
        self._wire_helper(process, self.remove_progress, self._remove_finished)
        self._set_busy(self.remove_progress, self.remove_button, self.remove_preview_button)
        self.remove_progress.reset("Waiting for authentication...")
        self.statusBar().showMessage("Removing...")
        self._track(process)
        process.start()

    def _remove_finished(self, progress: Progress) -> None:
        self._set_idle(self.remove_button, self.remove_preview_button)
        if progress.failed:
            self.statusBar().showMessage("Removal failed; see the log")
        else:
            self.statusBar().showMessage("Removal finished")
            self.removal_list.clear()
            self.removal_panel.show_rows([], "Nothing to preview.")
        self.refresh_status()

    def cancel_remove(self) -> None:
        if self._confirm_cancel():
            self._cancel_running()
            self.remove_progress.append("!! cancellation requested")

    # -- app visibility ----------------------------------------------------

    def run_apps(self, *, dry_run: bool = False, switch: bool = False) -> None:
        if switch:
            self.tabs.setCurrentIndex(2)
        args = ["apps", "sync", "--json"]
        if dry_run:
            args.insert(2, "--dry-run")
        self._run_apps_process(args)

    def run_apps_undo(self) -> None:
        self._run_apps_process(["apps", "undo", "--json"])

    def _run_apps_process(self, args: list[str]) -> None:
        self.apps_panel.show_rows([("Working", "deswitch " + " ".join(args))])
        self.apps_changes.clear()
        process = CliProcess(commands.cli_argv(*args), self)
        process.completed.connect(self._apps_ready)
        process.failed.connect(self._apps_failed)
        self._track(process)
        process.start()

    def _apps_ready(self, payload: object, code: int) -> None:
        if not isinstance(payload, Mapping):
            self._apps_failed("apps returned an unexpected document")
            return
        self.apps_panel.show_rows(present.apps_rows(payload))
        self.apps_changes.setPlainText("\n".join(present.change_lines(payload)))
        if code != 0:
            self.statusBar().showMessage("App visibility finished with conflicts")
            QMessageBox.warning(
                self,
                "Conflicts",
                "Some files were left alone because they changed or are unmanaged; "
                "see the report.",
            )
        else:
            self.statusBar().showMessage("App visibility updated")

    def _apps_failed(self, message: str) -> None:
        self.apps_panel.show_rows([("Error", message)])
        self.statusBar().showMessage(message)

    # -- helper wiring -----------------------------------------------------

    def _wire_helper(self, process: HelperProcess, panel: ProgressPanel, done) -> None:
        process.event.connect(lambda event: self._on_helper_event(event, panel))
        process.progress.connect(panel.update_progress)
        process.stderr_line.connect(panel.append)
        process.finished.connect(panel.finish)
        process.finished.connect(done)
        process.failed.connect(lambda message: self._helper_failed(message, panel))

    def _on_helper_event(self, event: Event, panel: ProgressPanel) -> None:
        if event.kind in ("log", "replacing", "raw", "unknown"):
            panel.append(event.text if event.text else str(event.get("line", "")))

    def _helper_failed(self, message: str, panel: ProgressPanel) -> None:
        panel.append(f"!! {message}")
        panel.phase.setText(message)
        panel.cancel_button.setEnabled(False)
        self.statusBar().showMessage(message)
        QMessageBox.critical(self, "deswitch", message)

    # -- process bookkeeping ----------------------------------------------

    def _track(self, process: CliProcess | HelperProcess) -> None:
        self._processes.append(process)
        process.failed.connect(lambda _message: self._untrack(process))
        if isinstance(process, CliProcess):
            process.completed.connect(lambda *_args: self._untrack(process))
        else:
            process.finished.connect(lambda _progress: self._untrack(process))

    def _untrack(self, process: CliProcess | HelperProcess) -> None:
        if process in self._processes:
            self._processes.remove(process)
        process.deleteLater()

    def _cancel_running(self) -> None:
        for process in list(self._processes):
            process.cancel()

    def _confirm_cancel(self) -> bool:
        return QMessageBox.question(
            self,
            "Cancel",
            "Stop the running transaction?\n\n"
            "pacman cannot roll back a package it has already replaced. If the "
            "helper ignores the cancel request, the transaction finishes under "
            "pkexec and the state file records the outcome.",
        ) == QMessageBox.Yes

    def _set_busy(self, panel: ProgressPanel, *buttons: QPushButton) -> None:
        for button in buttons:
            button.setEnabled(False)
        panel.cancel_button.setEnabled(True)

    def _set_idle(self, *buttons: QPushButton) -> None:
        for button in buttons:
            button.setEnabled(True)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        running = [process for process in self._processes if process.is_running()]
        if running:
            answer = QMessageBox.question(
                self,
                "Transaction running",
                "A deswitch process is still running.\n\n"
                "Closing the window does not stop pacman: the elevated helper may "
                "keep going under pkexec and the state file will record the result. "
                "Close anyway?",
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self._cancel_running()
        event.accept()


def main(argv: Sequence[str] | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print(
            "deswitch: PySide6 not installed (pacman -S pyside6, or pip install 'deswitch[gui]')",
            file=sys.stderr,
        )
        return 1

    app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("deswitch")
    app.setApplicationDisplayName("deswitch")
    window = MainWindow()
    window.show()
    return int(app.exec())
