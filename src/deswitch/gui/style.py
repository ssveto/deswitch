"""The chosen look, translated from ``docs/mockups/04-mono.html`` to QSS.

Qt style sheets are a subset of CSS: colours, 1px borders, radii, padding,
font size/weight and the ``:hover``/``:checked``/``:disabled``/``:focus``
states. There are no shadows, transitions, sibling selectors or generated
content, so the mockup's vertical rules are adjacent ``QFrame`` lines and the
chip prefix is literal text. Every colour below appears in the mockup.
"""

from __future__ import annotations

from PySide6.QtWidgets import QApplication

PAPER = "#faf8f3"
INK = "#191917"
MUTED = "#6f6c64"
FAINT = "#918d84"
RULE = "#dcd7cc"
RULE_STRONG = "#c4beb1"
ACCENT = "#a8452a"
ACCENT_SOFT = "#f2e7e2"
HOVER = "#f3f0e9"
WARN = "#8a5a00"
OK = "#3f6b4f"
BAD = "#9c2b1f"
DISABLED = "#b3aea4"

STYLESHEET = """
QMainWindow, QDialog, QScrollArea {
    background: #faf8f3;
}
QScrollArea { border: 0; }
QWidget#page {
    background: #faf8f3;
}
QWidget {
    color: #191917;
    font-size: 13px;
}

/* -- header ------------------------------------------------------------ */
QFrame#header {
    border-bottom: 1px solid #191917;
}
QLabel#distro {
    font-size: 27px;
    font-weight: 700;
}
QLabel#distroMeta, QLabel#facts, QLabel#auth {
    color: #6f6c64;
    font-size: 12px;
}
QLabel#facts b { color: #191917; }

/* -- section headings -------------------------------------------------- */
QLabel#sectionTitle {
    font-size: 14px;
    font-weight: 600;
}
QLabel#sectionCount {
    color: #918d84;
    font-weight: 400;
}
QLabel#hint {
    color: #6f6c64;
    font-size: 12.5px;
}

/* -- installed rows ---------------------------------------------------- */
QFrame#row {
    border-bottom: 1px solid #dcd7cc;
}
QLabel#rowIndex, QLabel#rowMeta, QLabel#rowWarn {
    color: #918d84;
}
QLabel#rowIndex {
    font-size: 11px;
}
QLabel#rowMeta {
    color: #6f6c64;
    font-size: 12px;
}
QLabel#rowWarn {
    color: #8a5a00;
    font-size: 12px;
}
QLabel#rowName {
    font-size: 15px;
    font-weight: 600;
}
QLabel#chip {
    color: #3f6b4f;
    font-size: 11px;
}

/* -- buttons ----------------------------------------------------------- */
QPushButton {
    background: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    padding: 6px 10px;
    color: #6f6c64;
    text-align: center;
}
QPushButton:hover {
    color: #191917;
    border-color: #c4beb1;
}
QPushButton:disabled {
    color: #b3aea4;
}
QPushButton:disabled:hover {
    border-color: transparent;
}
QPushButton:focus {
    border-color: #c4beb1;
    color: #191917;
}
QPushButton#danger {
    color: #9c2b1f;
}
QPushButton#danger:hover {
    background: #f2e7e2;
    border-color: #e3c3ba;
    color: #9c2b1f;
}
QPushButton#danger:disabled {
    color: #b3aea4;
}
QPushButton#link {
    border: 0;
    padding: 2px;
    color: #6f6c64;
}
QPushButton#link:hover {
    color: #a8452a;
    text-decoration: underline;
}
QPushButton#primary {
    background: #191917;
    border: 1px solid #191917;
    color: #faf8f3;
    font-weight: 600;
    padding: 9px 20px;
}
QPushButton#primary:hover {
    background: #34342f;
    border-color: #34342f;
    color: #faf8f3;
}
QPushButton#primary:disabled {
    background: #dcd7cc;
    border-color: #dcd7cc;
    color: #918d84;
}
QPushButton#outline {
    border-color: #c4beb1;
    color: #191917;
    padding: 9px 16px;
}
QPushButton#outline:hover {
    border-color: #191917;
}
QPushButton#dangerOutline {
    border: 1px solid #e3c3ba;
    color: #9c2b1f;
    padding: 9px 16px;
}
QPushButton#dangerOutline:hover {
    background: #f2e7e2;
    border-color: #d9a9a0;
    color: #9c2b1f;
}
QPushButton#dangerOutline:disabled {
    border-color: #dcd7cc;
    color: #b3aea4;
}

/* -- deck row ---------------------------------------------------------- */
QPushButton#deck {
    border: 0;
    border-bottom: 2px solid transparent;
    border-radius: 0;
    padding: 0;
    text-align: left;
    background: transparent;
}
QPushButton#deck:hover {
    background: #f3f0e9;
}
QPushButton#deck:checked {
    background: #f6f2ea;
    border-bottom: 2px solid #a8452a;
}
QPushButton#deck:focus {
    background: #f3f0e9;
}
QLabel#deckName {
    font-size: 15px;
    font-weight: 600;
}
QLabel#deckName[selected="true"] {
    color: #a8452a;
}
QLabel#deckDesc {
    color: #6f6c64;
    font-size: 12px;
}
QLabel#deckMeta {
    color: #918d84;
    font-size: 11px;
}
QLabel#deckMeta[selected="true"] {
    color: #a8452a;
}
QFrame#vline {
    background: #dcd7cc;
    max-width: 1px;
    min-width: 1px;
    border: 0;
}
QFrame#hline {
    background: #dcd7cc;
    max-height: 1px;
    min-height: 1px;
    border: 0;
}

/* -- review ------------------------------------------------------------ */
QFrame#review {
    border-top: 1px solid #dcd7cc;
}
QLabel#reviewTitle {
    font-size: 17px;
    font-weight: 600;
}
QLabel#reviewSub {
    color: #6f6c64;
    font-size: 12px;
}
QLabel#fieldLabel {
    color: #918d84;
    font-size: 12px;
}
QLabel#fieldValue {
    font-size: 12.5px;
}
QLabel#fieldWarn {
    color: #8a5a00;
    font-size: 12.5px;
}
QPushButton#tier {
    border: 1px solid transparent;
    border-radius: 3px;
    padding: 4px 10px;
    font-size: 12px;
}
QPushButton#tier:hover {
    border-color: #c4beb1;
    color: #191917;
}
QPushButton#tier:checked {
    border-color: #a8452a;
    color: #a8452a;
}
QCheckBox {
    color: #6f6c64;
    font-size: 12.5px;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 13px;
    height: 13px;
    border: 1px solid #c4beb1;
    background: transparent;
}
QCheckBox::indicator:checked {
    background: #191917;
    border-color: #191917;
}
QCheckBox::indicator:disabled {
    border-color: #dcd7cc;
}

/* -- progress ---------------------------------------------------------- */
QLabel#phaseLabel {
    color: #6f6c64;
    font-size: 12px;
}
QProgressBar {
    border: 0;
    border-radius: 2px;
    background: #dcd7cc;
    max-height: 6px;
    min-height: 6px;
}
QProgressBar::chunk {
    background: #191917;
    border-radius: 2px;
}
QPlainTextEdit#log {
    background: #f6f2ea;
    border: 1px solid #dcd7cc;
    border-radius: 3px;
    color: #6f6c64;
    font-family: monospace;
    font-size: 11px;
}

/* -- lists (removal dialog) -------------------------------------------- */
QListWidget {
    background: #faf8f3;
    border: 1px solid #dcd7cc;
    border-radius: 3px;
    padding: 4px;
}
QListWidget::item {
    padding: 3px 6px;
}
QListWidget::item:selected {
    background: #f2e7e2;
    color: #191917;
}

/* -- footer ------------------------------------------------------------ */
QStatusBar {
    background: #faf8f3;
    border-top: 1px solid #dcd7cc;
    color: #918d84;
    font-size: 12px;
}
QStatusBar::item {
    border: 0;
}
QStatusBar QLabel {
    color: #918d84;
    font-size: 12px;
}
QStatusBar QLabel#footerStatus {
    color: #3f6b4f;
}
QFrame#footer {
    border-top: 1px solid #dcd7cc;
}
QLabel#footNote, QLabel#footerStatus {
    color: #918d84;
    font-size: 12px;
}

/* -- scrollbars -------------------------------------------------------- */
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #c4beb1;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover {
    background: #918d84;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
"""


def apply(app: QApplication) -> None:
    app.setStyleSheet(STYLESHEET)
