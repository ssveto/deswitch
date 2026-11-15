"""QProcess wiring tests.

These start a throwaway ``python -c`` child to speak the helper protocol. They
never run pacman, touch the user's XDG tree, or open a network connection. The
module is skipped when PySide6 is not installed (it is an optional extra).
"""

from __future__ import annotations

import sys

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402

from deswitch.gui.process import CliProcess, HelperProcess  # noqa: E402

STREAM_SCRIPT = r"""
import json
import sys
import time

request = json.load(sys.stdin)


def emit(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


emit({"event": "plan", "state": "accepted", "profile": request["profile"], "packages": 2})
emit({"event": "phase", "name": "install", "state": "start", "total": 2})
sys.stdout.write('{"event": "pkg", "name": "dol')
sys.stdout.flush()
time.sleep(0.02)
sys.stdout.write('phin", "current": 1, "total": 2}\n')
sys.stdout.flush()
emit({"event": "log", "line": request["profile"] + " log"})
emit({"event": "done", "exit": 0})
"""


def wait_for(signal, timeout_ms: int = 15000):
    loop = QEventLoop()
    captured: list[tuple] = []

    def slot(*args):
        captured.append(args)
        loop.quit()

    signal.connect(slot)
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout_ms)
    loop.exec()
    signal.disconnect(slot)
    assert captured, "signal never fired"
    return captured[0]


def python(script: str) -> list[str]:
    return [sys.executable, "-u", "-c", script]


def test_cli_process_parses_a_json_document(qt_app):
    process = CliProcess(python("import json; print(json.dumps({'version': 1}))"))
    assert process.start() is True

    payload, code = wait_for(process.completed)
    assert payload == {"version": 1}
    assert code == 0


def test_cli_process_keeps_json_from_a_nonzero_exit(qt_app):
    script = "import json, sys; print(json.dumps({'conflict': 1})); sys.exit(1)"
    process = CliProcess(python(script))
    process.start()

    payload, code = wait_for(process.completed)
    assert payload == {"conflict": 1}
    assert code == 1


def test_cli_process_reports_unparseable_output(qt_app):
    process = CliProcess(python("print('not json')"))
    process.start()

    (message,) = wait_for(process.failed)
    assert "could not parse" in message


def test_cli_process_surfaces_stderr_when_nothing_was_printed(qt_app):
    script = "import sys; sys.stderr.write('state is unreadable\\n'); sys.exit(1)"
    process = CliProcess(python(script))
    process.start()

    (message,) = wait_for(process.failed)
    assert "state is unreadable" in message


def test_cli_process_reports_a_missing_binary(qt_app):
    process = CliProcess(["/nonexistent/deswitch"])
    process.start()

    (message,) = wait_for(process.failed)
    assert "cannot run" in message


def test_helper_process_streams_split_lines_into_progress(qt_app):
    process = HelperProcess(python(STREAM_SCRIPT), {"profile": "kde"})
    kinds: list[str] = []
    percents: list[float] = []
    process.event.connect(lambda event: kinds.append(event.kind))
    process.progress.connect(lambda progress: percents.append(round(progress.percent, 1)))
    assert process.start() is True

    (final,) = wait_for(process.finished)

    assert kinds == ["plan", "phase", "pkg", "log", "done"]
    assert 50.0 in percents
    assert final.plan_packages == 2
    assert final.total == 2
    assert final.package == "dolphin"
    assert final.log == ["kde log"]
    assert final.done is True
    assert final.exit_code == 0
    assert final.failed is False


def test_helper_process_without_a_done_event_still_finishes(qt_app):
    script = (
        "import json, sys; "
        "print(json.dumps({'event': 'plan', 'packages': 1})); "
        "print(json.dumps({'event': 'log', 'line': 'partial'}), end=''); "
        "sys.exit(5)"
    )
    process = HelperProcess(python(script), {})
    process.start()

    (final,) = wait_for(process.finished)

    assert final.done is False
    assert final.exit_code == 5
    assert final.failed is True
    assert "partial" in final.log


def test_helper_process_forwards_stderr_lines(qt_app):
    script = (
        "import json, sys; "
        "sys.stderr.write('warning: disk full\\n'); sys.stderr.flush(); "
        "print(json.dumps({'event': 'done', 'exit': 0}))"
    )
    process = HelperProcess(python(script), {})
    lines: list[str] = []
    process.stderr_line.connect(lines.append)
    process.start()

    wait_for(process.finished)
    assert lines == ["warning: disk full"]


def test_helper_process_cancel_stops_a_long_running_child(qt_app):
    script = "import time; time.sleep(30)"
    process = HelperProcess(python(script), {})
    assert process.start() is True
    assert process.wait_for_started(5000) is True

    process.cancel()
    (final,) = wait_for(process.finished, timeout_ms=10000)

    assert process.is_running() is False
    assert final.exit_code not in (None, 0)
