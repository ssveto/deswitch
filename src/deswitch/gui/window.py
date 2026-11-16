"""The main window: one page, four sections, no tabs.

Header (what deswitch sees), installed environments with a delete action, the
row of bundled environments, and the review for the selected one. The look is
``docs/mockups/04-mono.html`` applied through :mod:`deswitch.gui.style`.

The window still owns no policy. Plans, status, removal previews and app
visibility come from the CLI as JSON; privileged work runs in
``pkexec deswitch-helper`` under a ``QProcess``; presentation strings live in
:mod:`deswitch.gui.present`. The one core call made on the UI thread is
``load_all()``, which reads a few KiB of bundled TOML.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from deswitch import commands
from deswitch.core.events import Event, Progress
from deswitch.core.pkg import human_bytes
from deswitch.core.profiles import DEFAULT_TIER, TIERS, Profile, ProfileError, load_all
from deswitch.gui import present, style
from deswitch.gui.process import CliProcess, HelperProcess

# -- small widget helpers --------------------------------------------------


def _label(text: str = "", name: str = "", *, wrap: bool = False) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    if name:
        label.setObjectName(name)
    return label


def _value_label(text: str, name: str = "fieldValue") -> QLabel:
    label = _label(text, name, wrap=True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        child = item.widget()
        if child is not None:
            child.setParent(None)
            child.deleteLater()
        elif item.layout() is not None:
            _clear_layout(item.layout())


def _fill_form(form: QFormLayout, rows: Sequence[tuple[str, str, bool]]) -> None:
    while form.count():
        item = form.takeAt(0)
        child = item.widget()
        if child is not None:
            child.setParent(None)
            child.deleteLater()
    for key, value, warn in rows:
        name = "fieldWarn" if warn else "fieldValue"
        form.addRow(_label(key, "fieldLabel"), _value_label(value, name))


def _section(title: str) -> tuple[QWidget, QLabel]:
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    heading = _label(title, "sectionTitle")
    count = _label("", "sectionCount")
    layout.addWidget(heading)
    layout.addWidget(count)
    layout.addStretch(1)
    return row, count


# -- pieces ----------------------------------------------------------------


class ProgressPanel(QWidget):
    """Phase label, progress bar and the tail of the helper log."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.phase = _label("", "phaseLabel")
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setMinimumHeight(90)
        self.log.setMaximumHeight(180)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.phase)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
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


class DeckCard(QPushButton):
    """A checkable card for one profile.

    A ``QPushButton`` keeps the ``:checked`` styling and the button semantics
    (Space/Enter, focus), while child labels carry the typography. The labels
    are transparent for mouse events so the whole card stays clickable.
    """

    def __init__(self, profile: Profile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.profile_id = profile.id
        self.setObjectName("deck")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

        self.name_label = _label(profile.name, "deckName")
        self.desc_label = _label(profile.description, "deckDesc", wrap=True)
        self.meta_label = _label("", "deckMeta")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 18, 16, 15)
        layout.setSpacing(7)
        for widget in (self.name_label, self.desc_label, self.meta_label):
            widget.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            layout.addWidget(widget)
        layout.addStretch(1)
        self.setMinimumHeight(128)

    def set_meta(self, text: str) -> None:
        self.meta_label.setText(text)

    def set_selected(self, selected: bool) -> None:
        self.setChecked(selected)
        for label in (self.name_label, self.meta_label):
            label.setProperty("selected", "true" if selected else "false")
            label.style().unpolish(label)
            label.style().polish(label)


class RemovalDialog(QDialog):
    """Removal preview: what would go, what is kept, then the transaction."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Remove {name}")
        self.setMinimumWidth(560)
        self.setModal(True)

        title = _label(f"Remove {name}", "reviewTitle")
        self.hint = _label("Resolving what would be removed...", "hint", wrap=True)
        self.form = QFormLayout()
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(6)
        self.packages = QListWidget()
        self.packages.setMaximumHeight(180)
        self.packages.setSelectionMode(QAbstractItemView.NoSelection)
        self.packages.setFocusPolicy(Qt.NoFocus)
        self.progress = ProgressPanel()
        self.progress.setVisible(False)

        self.cancel_button = QPushButton("Cancel")
        self.remove_button = QPushButton("Remove", objectName="dangerOutline")
        self.remove_button.setEnabled(False)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.remove_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(self.hint)
        layout.addLayout(self.form)
        layout.addWidget(self.packages)
        layout.addWidget(self.progress)
        layout.addLayout(buttons)

    def set_preview(self, rows: Sequence[tuple[str, str, bool]], packages: Sequence[str]) -> None:
        _fill_form(self.form, rows)
        self.packages.clear()
        self.packages.addItems(list(packages))
        self.packages.setFixedHeight(min(180, 30 + 24 * len(packages)))
        self.hint.setText(
            "These are the packages deswitch recorded for this profile, minus "
            "anything another profile relies on."
        )
        self.remove_button.setEnabled(bool(packages))

    def fail(self, message: str) -> None:
        self.hint.setText(message)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
        if self.progress.isVisible() and self.progress.cancel_button.isEnabled():
            answer = QMessageBox.question(
                self,
                "Transaction running",
                "The removal is still running. Closing does not stop pacman; the "
                "helper keeps going under pkexec. Close anyway?",
            )
            if answer != QMessageBox.Yes:
                event.ignore()
                return
        event.accept()


class AppsDialog(QDialog):
    """App visibility, kept off the main page but one click away."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("App visibility")
        self.setMinimumWidth(560)
        self.setModal(False)

        title = _label("App visibility", "reviewTitle")
        hint = _label(
            "Writes OnlyShowIn overrides and <desktop>-mimeapps.list so each "
            "environment only shows its own apps. Unprivileged.",
            "hint",
            wrap=True,
        )
        self.dry_run = QCheckBox("Dry run")
        self.form = QFormLayout()
        self.form.setContentsMargins(0, 0, 0, 0)
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(6)
        self.changes = QPlainTextEdit()
        self.changes.setObjectName("log")
        self.changes.setReadOnly(True)
        self.changes.setMaximumBlockCount(500)

        self.sync_button = QPushButton("Sync", objectName="primary")
        self.undo_button = QPushButton("Undo", objectName="outline")

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.addWidget(self.dry_run)
        buttons.addStretch(1)
        buttons.addWidget(self.undo_button)
        buttons.addWidget(self.sync_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(12)
        layout.addWidget(title)
        layout.addWidget(hint)
        layout.addLayout(buttons)
        layout.addLayout(self.form)
        layout.addWidget(self.changes)

    def set_rows(self, rows: Sequence[tuple[str, str, bool]]) -> None:
        _fill_form(self.form, rows)


class MainWindow(QMainWindow):
    def __init__(self, parent: QWidget | None = None, *, autostart: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("deswitch")
        self.resize(960, 860)

        self.profiles: dict[str, Profile] = self._load_profiles()
        self.status_doc: Mapping[str, object] | None = None
        self.system_doc: Mapping[str, object] | None = None
        self.plan_doc: Mapping[str, object] | None = None
        self.selected: str | None = None
        self.tier = DEFAULT_TIER
        self._processes: list[CliProcess | HelperProcess] = []
        self._apps_dialog: AppsDialog | None = None
        self._removal_dialog: RemovalDialog | None = None
        self._removal_payload: dict[str, object] | None = None

        self.setCentralWidget(self._build_page())
        self._status("Starting...")
        self._rebuild_installed()
        if autostart:
            self.refresh_system()
            self.refresh_status()

    # -- construction ------------------------------------------------------

    @staticmethod
    def _load_profiles() -> dict[str, Profile]:
        try:
            return load_all()
        except ProfileError:
            return {}

    def _build_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("page")
        page_layout = QVBoxLayout(page)
        page_layout.setContentsMargins(30, 26, 30, 22)
        page_layout.setSpacing(0)

        page_layout.addWidget(self._build_header())
        page_layout.addWidget(self._build_installed())
        page_layout.addWidget(self._build_available())
        page_layout.addWidget(self._build_review())
        page_layout.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        scroll.setFrameShape(QFrame.NoFrame)

        shell = QWidget()
        shell_layout = QVBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        shell_layout.addWidget(scroll, 1)
        shell_layout.addWidget(self._build_footer())
        return shell

    def _build_header(self) -> QWidget:
        self.header = QFrame()
        self.header.setObjectName("header")
        self.header_distro = _label("deswitch", "distro")
        self.header_meta = _label("reading system information...", "distroMeta")
        self.facts_user = _label("", "facts")
        self.facts_session = _label("", "facts")
        self.facts_auth = _label("", "auth")
        for label in (self.facts_user, self.facts_session, self.facts_auth):
            label.setAlignment(Qt.AlignRight)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(3)
        left.addWidget(self.header_distro)
        left.addWidget(self.header_meta)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(2)
        right.addWidget(self.facts_user)
        right.addWidget(self.facts_session)
        right.addWidget(self.facts_auth)

        layout = QHBoxLayout(self.header)
        layout.setContentsMargins(0, 0, 0, 16)
        layout.addLayout(left)
        layout.addStretch(1)
        layout.addLayout(right)
        return self.header

    def _build_installed(self) -> QWidget:
        self.installed_title, self.installed_count = _section("Installed environments")
        self.installed_hint = _label("Nothing installed by deswitch yet.", "hint")
        self.installed_hint.setVisible(False)
        self.installed_rows = QVBoxLayout()
        self.installed_rows.setContentsMargins(0, 0, 0, 0)
        self.installed_rows.setSpacing(0)

        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 24, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.installed_title)
        layout.addWidget(self.installed_hint)
        layout.addLayout(self.installed_rows)
        return wrapper

    def _build_available(self) -> QWidget:
        title, count = _section("Available")
        self.available_count = count

        self.decks: dict[str, DeckCard] = {}
        decks = QWidget()
        deck_layout = QVBoxLayout(decks)
        deck_layout.setContentsMargins(0, 0, 0, 0)
        deck_layout.setSpacing(0)

        # Four cards per row: with eight bundled profiles a single row would
        # squeeze every description to a few words.
        columns = 4
        profile_ids = sorted(self.profiles)
        for start in range(0, len(profile_ids), columns):
            if start:
                rule = QFrame()
                rule.setObjectName("hline")
                rule.setAttribute(Qt.WA_StyledBackground, True)
                deck_layout.addWidget(rule)

            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(0)
            for index, profile_id in enumerate(profile_ids[start : start + columns]):
                if index:
                    line = QFrame()
                    line.setObjectName("vline")
                    line.setFixedWidth(1)
                    line.setAttribute(Qt.WA_StyledBackground, True)
                    row_layout.addWidget(line)
                deck = DeckCard(self.profiles[profile_id])
                deck.set_meta(present.deck_meta(self.tier, installed=False))
                deck.clicked.connect(
                    lambda _checked=False, pid=profile_id: self.select_profile(pid)
                )
                self.decks[profile_id] = deck
                row_layout.addWidget(deck, 1)
            deck_layout.addWidget(row)

        wrapper = QWidget()
        layout = QVBoxLayout(wrapper)
        layout.setContentsMargins(0, 26, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(decks)
        self.available_count.setText(f"{self.tier} tier")
        return wrapper

    def _build_review(self) -> QWidget:
        self.review = QFrame()
        self.review.setObjectName("review")
        self.review_title = _label("", "reviewTitle")
        self.review_sub = _label("", "reviewSub")
        self.review_hint = _label(
            "Select an environment to see what would be installed.", "hint"
        )

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(12)
        head.addWidget(self.review_title)
        head.addWidget(self.review_sub)
        head.addStretch(1)

        self.review_grid = QGridLayout()
        self.review_grid.setContentsMargins(0, 0, 0, 0)
        self.review_grid.setHorizontalSpacing(16)
        self.review_grid.setVerticalSpacing(6)

        self.snapshot_box = QCheckBox("Take a pre-install snapshot")
        self.snapshot_box.setEnabled(False)

        self.tier_group = QButtonGroup(self)
        self.tier_group.setExclusive(True)
        self.tier_buttons: dict[str, QPushButton] = {}
        for tier in TIERS:
            button = QPushButton(tier, objectName="tier")
            button.setCheckable(True)
            button.setChecked(tier == self.tier)
            button.clicked.connect(lambda _checked=False, name=tier: self.select_tier(name))
            self.tier_group.addButton(button)
            self.tier_buttons[tier] = button

        self.resolve_button = QPushButton("Resolve plan", objectName="outline")
        self.resolve_button.clicked.connect(self.resolve_plan)
        self.apply_button = QPushButton("Install", objectName="primary")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_plan)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(6)
        actions.addWidget(self.snapshot_box)
        actions.addStretch(1)
        for tier in TIERS:
            actions.addWidget(self.tier_buttons[tier])
        actions.addSpacing(8)
        actions.addWidget(self.resolve_button)
        actions.addWidget(self.apply_button)

        self.install_progress = ProgressPanel()
        self.install_progress.setVisible(False)
        self.install_progress.cancel_button.clicked.connect(self.cancel_install)

        self.review_body = QWidget()
        body = QVBoxLayout(self.review_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)
        body.addLayout(head)
        body.addLayout(self.review_grid)
        body.addLayout(actions)
        body.addWidget(self.install_progress)

        layout = QVBoxLayout(self.review)
        layout.setContentsMargins(0, 22, 0, 18)
        layout.setSpacing(10)
        layout.addWidget(self.review_hint)
        layout.addWidget(self.review_body)
        self._clear_review()
        self.review_body.setVisible(False)
        return self.review

    def _build_footer(self) -> QWidget:
        footer = QFrame()
        footer.setObjectName("footer")
        self.footer_status = _label("", "footerStatus")
        version = _label("deswitch 0.1.0", "footNote")
        self.sync_link = QPushButton("Sync app visibility", objectName="link")
        self.sync_link.setCursor(Qt.PointingHandCursor)
        self.sync_link.clicked.connect(self.open_apps)

        layout = QHBoxLayout(footer)
        layout.setContentsMargins(30, 10, 30, 10)
        layout.setSpacing(16)
        layout.addWidget(version)
        layout.addWidget(self.sync_link)
        layout.addStretch(1)
        layout.addWidget(self.footer_status)
        return footer

    # -- header and status -------------------------------------------------

    def refresh_system(self) -> None:
        process = CliProcess(commands.cli_argv("detect", "--json"), self)
        process.completed.connect(self._system_ready)
        process.failed.connect(self._background_failed)
        self._track(process)
        process.start()

    def _system_ready(self, payload: object, _code: int) -> None:
        if not isinstance(payload, Mapping):
            self._background_failed("detect returned an unexpected document")
            return
        self.system_doc = payload
        os_info = payload.get("os")
        os_name = ""
        family = ""
        if isinstance(os_info, Mapping):
            os_name = str(os_info.get("name") or os_info.get("id") or "")
            family = "Arch family" if os_info.get("arch") is True else "not Arch"
        self.header_distro.setText(os_name or "Linux")
        self.header_meta.setText(self._system_meta(payload, family))

        user = str(payload.get("user") or "user")
        host = str(payload.get("host") or "")
        self.facts_user.setText(f"{user} on {host}" if host else user)
        desktop = str(payload.get("current_desktop") or "no session")
        manager = str(payload.get("display_manager") or "no display manager")
        self.facts_session.setText(f"{desktop} session · {manager} login")
        self.facts_auth.setText(self._auth_line(payload))
        self._rebuild_installed()
        self._refresh_deck_meta()
        self._update_footer_auth()

    @staticmethod
    def _system_meta(payload: Mapping[str, object], family: str) -> str:
        parts = [family]
        kernel = payload.get("kernel")
        if isinstance(kernel, str) and kernel:
            parts.append(f"kernel {kernel}")
        root_fs = payload.get("root_fs")
        tools = payload.get("snapshot_tools")
        if isinstance(root_fs, str) and root_fs:
            line = root_fs
            if isinstance(tools, list) and tools:
                line += f" with {', '.join(str(tool) for tool in tools)}"
            parts.append(line)
        return " · ".join(parts)

    @staticmethod
    def _auth_line(payload: Mapping[str, object]) -> str:
        pkexec = "pkexec ready" if commands.pkexec_available() else "pkexec missing"
        agent = payload.get("polkit_agent")
        if isinstance(agent, str) and agent:
            return f"{pkexec} · {agent} running"
        return f"{pkexec} · no polkit agent"

    def _update_footer_auth(self) -> None:
        if self.system_doc is None:
            return
        available = commands.pkexec_available()
        agent = self.system_doc.get("polkit_agent")
        if not available:
            self.footer_status.setText("pkexec missing; installation needs polkit")
        elif isinstance(agent, str) and agent:
            self.footer_status.setText("pkexec ready")
        else:
            self.footer_status.setText("polkit agent not detected")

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
        self._rebuild_installed()
        self._refresh_deck_meta()
        installed = present.installed_profiles(payload)
        self._status(
            f"{len(installed)} installed profile(s)" if installed
            else "Nothing installed by deswitch yet"
        )

    def _background_failed(self, message: str) -> None:
        self._status(message)

    def _status(self, message: str) -> None:
        self.footer_status.setText(message)

    # -- installed rows ----------------------------------------------------

    def _rebuild_installed(self) -> None:
        if not hasattr(self, "installed_rows") or self.status_doc is None:
            return
        _clear_layout(self.installed_rows)
        rows = [
            row for row in present.status_rows(self.status_doc)
            if row.get("installed") is True
        ]
        self.installed_count.setText(str(len(rows)))
        self.installed_hint.setVisible(not rows)

        current_desktop = ""
        if self.system_doc is not None:
            value = self.system_doc.get("current_desktop")
            if isinstance(value, str):
                current_desktop = value

        for index, row in enumerate(rows, start=1):
            token = str(row.get("desktop_token") or "")
            current = present.is_current_desktop(current_desktop, token) if token else False
            view = present.installed_view(row, current=current)
            self.installed_rows.addWidget(self._installed_row(index, view))

    def _installed_row(self, index: int, view: Mapping[str, object]) -> QWidget:
        frame = QFrame()
        frame.setObjectName("row")

        number = _label(f"{index:02d}", "rowIndex")
        number.setFixedWidth(26)

        who = QVBoxLayout()
        who.setContentsMargins(0, 0, 0, 0)
        who.setSpacing(2)
        who.addWidget(_label(str(view.get("name") or "?"), "rowName"))
        meta = _label(str(view.get("meta") or ""), "rowMeta")
        who.addWidget(meta)
        warn = str(view.get("warn") or "")
        if warn:
            who.addWidget(_label(warn, "rowWarn"))

        delete = QPushButton("Delete", objectName="danger")
        delete.setEnabled(bool(view.get("can_remove")))
        profile_id = str(view.get("id") or "")
        delete.clicked.connect(lambda _checked=False, pid=profile_id: self.open_removal(pid))

        layout = QHBoxLayout(frame)
        layout.setContentsMargins(2, 14, 2, 14)
        layout.setSpacing(16)
        layout.addWidget(number)
        layout.addLayout(who, 1)
        if view.get("current"):
            layout.addWidget(_label("· Current session", "chip"))
        layout.addWidget(delete)
        return frame

    # -- selection and plans -----------------------------------------------

    def select_profile(self, profile_id: str) -> None:
        if profile_id not in self.profiles:
            return
        self.selected = profile_id
        self.plan_doc = None
        for pid, deck in self.decks.items():
            deck.set_selected(pid == profile_id)
        self.review_hint.setVisible(False)
        self.review_body.setVisible(True)
        self.review_title.setText(f"Install {self.profiles[profile_id].name}")
        self.review_sub.setText("resolving...")
        self._clear_review()
        self.resolve_plan()

    def select_tier(self, tier: str) -> None:
        if tier not in TIERS:
            return
        self.tier = tier
        self.tier_buttons[tier].setChecked(True)
        self._refresh_deck_meta()
        if self.selected is not None:
            self.resolve_plan()

    def _refresh_deck_meta(self) -> None:
        self.available_count.setText(f"{self.tier} tier")
        for profile_id, deck in self.decks.items():
            deck.set_meta(
                present.deck_meta(self.tier, installed=self._is_installed(profile_id))
            )

    def _clear_review(self) -> None:
        _clear_layout(self.review_grid)
        self.plan_doc = None
        self.apply_button.setEnabled(False)
        self.snapshot_box.setEnabled(False)
        self.snapshot_box.setChecked(False)
        self._refresh_deck_meta()

    def _is_installed(self, profile_id: str) -> bool:
        if self.status_doc is None:
            return False
        return any(
            row.get("id") == profile_id
            for row in present.installed_profiles(self.status_doc)
        )

    def resolve_plan(self) -> None:
        if self.selected is None:
            return
        argv = commands.cli_argv("plan", self.selected, "--tier", self.tier, "--json")
        self.plan_doc = None
        self.apply_button.setEnabled(False)
        self.snapshot_box.setEnabled(False)
        self._status(f"Resolving {self.selected}...")
        process = CliProcess(argv, self)
        process.completed.connect(self._plan_ready)
        process.failed.connect(self._plan_failed)
        self._track(process)
        process.start()

    def _plan_ready(self, payload: object, _code: int) -> None:
        if not isinstance(payload, Mapping):
            self._plan_failed("plan returned an unexpected document")
            return
        profile_id = str(payload.get("profile") or self.selected or "")
        # A slower response for an earlier selection must not overwrite the
        # review the user is looking at now.
        if profile_id != self.selected or payload.get("tier") != self.tier:
            return
        self.plan_doc = payload
        session = None
        if self.status_doc is not None:
            session = present.session_of(self.status_doc, profile_id)
        self.review_title.setText(f"Install {self._profile_name(profile_id)}")
        self.review_sub.setText(present.plan_summary(payload))

        _clear_layout(self.review_grid)
        rows = present.review_rows(payload, session=session)
        for row_index, (label, value, warn) in enumerate(rows):
            self.review_grid.addWidget(_label(label, "fieldLabel"), row_index, 0, Qt.AlignTop)
            name = "fieldWarn" if warn else "fieldValue"
            self.review_grid.addWidget(_value_label(value, name), row_index, 1)
        self.review_grid.setColumnStretch(1, 1)

        available = present.snapshot_requested(payload)
        self.snapshot_box.setEnabled(available)
        self.snapshot_box.setChecked(available)
        noop = present.plan_is_noop(payload)
        self.apply_button.setEnabled(not noop and commands.pkexec_available())
        if noop:
            self._status("Already satisfied; nothing to do")
        elif not commands.pkexec_available():
            self._status("pkexec not found; installation needs polkit")
        else:
            self._status("Plan ready")

    def _plan_failed(self, message: str) -> None:
        self.review_sub.setText("")
        _clear_layout(self.review_grid)
        warn = _label(message, "fieldWarn", wrap=True)
        self.review_grid.addWidget(warn, 0, 0, 1, 2)
        self.apply_button.setEnabled(False)
        self._status(message)

    def _profile_name(self, profile_id: str) -> str:
        profile = self.profiles.get(profile_id)
        return profile.name if profile is not None else profile_id

    def _is_current(self, profile_id: str) -> bool:
        profile = self.profiles.get(profile_id)
        if profile is None or self.system_doc is None:
            return False
        value = self.system_doc.get("current_desktop")
        return isinstance(value, str) and present.is_current_desktop(value, profile.desktop_token)

    # -- install -----------------------------------------------------------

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
        self.install_progress.setVisible(True)
        self.install_progress.reset("Waiting for authentication...")
        self._status("Installing...")
        self._track(process)
        process.start()

    def _install_finished(self, progress: Progress) -> None:
        self._set_idle(self.apply_button, self.resolve_button)
        if progress.failed:
            self._status("Installation failed; see the log")
        else:
            self._status("Installation finished; sync app visibility next")
        self.refresh_status()

    def cancel_install(self) -> None:
        if self._confirm_cancel():
            self._cancel_running()
            self.install_progress.append("!! cancellation requested")

    # -- removal -----------------------------------------------------------

    def open_removal(self, profile_id: str) -> None:
        profile = self.profiles.get(profile_id)
        if profile is None:
            return
        if self._is_current(profile_id):
            self._status("Cannot remove the session you are running")
            return
        self._status(f"Previewing removal of {profile.name}...")
        dialog = RemovalDialog(profile.name, self)
        dialog.cancel_button.clicked.connect(dialog.reject)
        dialog.remove_button.clicked.connect(lambda: self.remove_profile(dialog))
        self._removal_dialog = dialog
        self._removal_payload = None
        dialog.show()
        dialog.raise_()

        process = CliProcess(commands.cli_argv("remove", profile_id, "--json"), self)
        process.completed.connect(lambda payload, code: self._removal_ready(payload, code, dialog))
        process.failed.connect(lambda message: self._removal_failed(message, dialog))
        self._track(process)
        process.start()

    def _removal_ready(self, payload: object, _code: int, dialog: RemovalDialog) -> None:
        if not isinstance(payload, Mapping):
            self._removal_failed("remove returned an unexpected document", dialog)
            return
        self._removal_payload = present.removal_payload(payload)
        packages = [str(name) for name in self._removal_payload["packages"]]
        rows = [(label, value, False) for label, value in present.removal_rows(payload)]
        dialog.set_preview(rows, packages)
        dialog.remove_button.setEnabled(bool(packages) and commands.pkexec_available())
        self._status("Removal preview ready")

    def _removal_failed(self, message: str, dialog: RemovalDialog) -> None:
        dialog.fail(message)
        dialog.remove_button.setEnabled(False)
        self._status(message)

    def remove_profile(self, dialog: RemovalDialog) -> None:
        if self._removal_payload is None:
            return
        count = len(self._removal_payload["packages"])
        profile = str(self._removal_payload.get("profile", "?"))
        if QMessageBox.question(
            dialog,
            "Remove",
            f"Remove {count} packages recorded for {profile}?\n\n"
            "Packages another profile relies on are kept.",
        ) != QMessageBox.Yes:
            return

        process = HelperProcess(commands.helper_argv("remove"), self._removal_payload, dialog)
        done = lambda progress: self._remove_finished(progress, dialog)  # noqa: E731
        self._wire_helper(process, dialog.progress, done)
        dialog.progress.setVisible(True)
        dialog.progress.reset("Waiting for authentication...")
        dialog.remove_button.setEnabled(False)
        self._status("Removing...")
        self._track(process)
        process.start()

    def _remove_finished(self, progress: Progress, dialog: RemovalDialog) -> None:
        if progress.failed:
            self._status("Removal failed; see the log")
        else:
            self._status("Removal finished")
            dialog.remove_button.setEnabled(False)
        self.refresh_status()

    # -- app visibility ----------------------------------------------------

    def open_apps(self) -> None:
        if self._apps_dialog is None:
            dialog = AppsDialog(self)
            dialog.sync_button.clicked.connect(
                lambda: self.run_apps(dry_run=dialog.dry_run.isChecked())
            )
            dialog.undo_button.clicked.connect(self.run_apps_undo)
            self._apps_dialog = dialog
        self._apps_dialog.show()
        self._apps_dialog.raise_()
        self._apps_dialog.activateWindow()

    def run_apps(self, *, dry_run: bool = False) -> None:
        if self._apps_dialog is None:
            self.open_apps()
        args = ["apps", "sync", "--json"]
        if dry_run:
            args.insert(2, "--dry-run")
        self._run_apps_process(args)

    def run_apps_undo(self) -> None:
        if self._apps_dialog is None:
            self.open_apps()
        self._run_apps_process(["apps", "undo", "--json"])

    def _run_apps_process(self, args: list[str]) -> None:
        dialog = self._apps_dialog
        if dialog is not None:
            dialog.set_rows([("Working", "deswitch " + " ".join(args), False)])
            dialog.changes.clear()
        process = CliProcess(commands.cli_argv(*args), self)
        process.completed.connect(self._apps_ready)
        process.failed.connect(self._apps_failed)
        self._track(process)
        process.start()

    def _apps_ready(self, payload: object, code: int) -> None:
        if not isinstance(payload, Mapping):
            self._apps_failed("apps returned an unexpected document")
            return
        if self._apps_dialog is not None:
            rows = [(label, value, False) for label, value in present.apps_rows(payload)]
            self._apps_dialog.set_rows(rows)
            self._apps_dialog.changes.setPlainText("\n".join(present.change_lines(payload)))
        if code != 0:
            self._status("App visibility finished with conflicts")
        else:
            self._status("App visibility updated")

    def _apps_failed(self, message: str) -> None:
        if self._apps_dialog is not None:
            self._apps_dialog.set_rows([("Error", message, False)])
        self._status(message)

    # -- helpers -----------------------------------------------------------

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
        self._status(message)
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

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802 - Qt override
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
            "deswitch: PySide6 not installed (install pyside6, or pip install 'deswitch[gui]')",
            file=sys.stderr,
        )
        return 1

    app = QApplication(list(argv) if argv is not None else sys.argv)
    app.setApplicationName("deswitch")
    app.setApplicationDisplayName("deswitch")
    style.apply(app)
    window = MainWindow()
    window.show()
    return int(app.exec())
