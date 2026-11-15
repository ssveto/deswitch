"""QProcess wiring for the GUI.

Long-running work never runs on the UI thread. Two shapes are needed:

* :class:`CliProcess` runs an unprivileged ``deswitch`` command that prints one
  JSON document when it finishes (``plan --json``, ``status --json``, ...).
* :class:`HelperProcess` runs ``pkexec deswitch-helper ...`` and consumes the
  newline-delimited event protocol incrementally, feeding ``core.events``.

Both force a C locale: pacman is localised and the CLI parses its output.
Neither class interprets events itself; ``Progress`` from ``core.events`` does.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from deswitch.core.events import Progress, parse_line


def _c_locale_process(parent: QObject) -> QProcess:
    process = QProcess(parent)
    process.setProcessChannelMode(QProcess.SeparateChannels)
    environment = QProcessEnvironment.systemEnvironment()
    environment.insert("LC_ALL", "C")
    environment.insert("LANG", "C")
    process.setProcessEnvironment(environment)
    return process


class _BaseProcess(QObject):
    """Shared start/stop/stderr handling for the two process shapes."""

    stderr_line = Signal(str)
    failed = Signal(str)

    def __init__(self, argv: Sequence[str], parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.argv = list(argv)
        self._process = _c_locale_process(self)
        self._stderr_buffer = bytearray()
        self._stderr_lines: list[str] = []
        self._started = False
        self._failed = False
        self._stdout = bytearray()
        self._process.readyReadStandardError.connect(self._read_stderr)
        self._process.errorOccurred.connect(self._on_error)
        self._kill_timer = QTimer(self)
        self._kill_timer.setSingleShot(True)
        self._kill_timer.timeout.connect(self._kill)

    @property
    def stderr_text(self) -> str:
        return "\n".join(self._stderr_lines).strip()

    def is_running(self) -> bool:
        return self._process.state() != QProcess.NotRunning

    def cancel(self) -> None:
        """Ask the process to stop, then kill it if it does not.

        Note: when argv starts with ``pkexec``, the elevated child may outlive
        the terminated pkexec process. The helper's state file and lock keep the
        machine consistent; the GUI documents that a running pacman transaction
        cannot be safely interrupted.
        """
        if not self.is_running():
            return
        self._process.terminate()
        self._kill_timer.start(5000)

    def wait_for_started(self, timeout_ms: int = 10000) -> bool:
        return self._process.waitForStarted(timeout_ms)

    def _start(self) -> bool:
        if self._started:
            return False
        self._started = True
        self._process.start(self.argv[0], self.argv[1:])
        return True

    def _kill(self) -> None:
        if self.is_running():
            self._process.kill()

    def _read_stderr(self) -> None:
        self._stderr_buffer.extend(bytes(self._process.readAllStandardError().data()))
        while b"\n" in self._stderr_buffer:
            raw, _, rest = self._stderr_buffer.partition(b"\n")
            self._stderr_buffer = bytearray(rest)
            line = raw.decode("utf-8", "replace").rstrip("\r")
            if line:
                self._stderr_lines.append(line)
                self.stderr_line.emit(line)

    def _flush_stderr(self) -> None:
        if self._stderr_buffer:
            line = bytes(self._stderr_buffer).decode("utf-8", "replace").rstrip("\r")
            self._stderr_buffer.clear()
            if line:
                self._stderr_lines.append(line)
                self.stderr_line.emit(line)

    def _on_error(self, error: QProcess.ProcessError) -> None:
        if error != QProcess.FailedToStart or self._failed:
            return
        self._failed = True
        self.failed.emit(f"cannot run {self.argv[0]}: {self._process.errorString()}")


class CliProcess(_BaseProcess):
    """Run a CLI command and parse the single JSON document it prints."""

    completed = Signal(object, int)  # payload, exit code

    def start(self) -> bool:
        if not self._start():
            return False
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.finished.connect(self._on_finished)
        return True

    def _read_stdout(self) -> None:
        self._stdout.extend(bytes(self._process.readAllStandardOutput().data()))

    def _on_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read_stdout()
        self._flush_stderr()
        if self._failed:
            return
        text = bytes(self._stdout).decode("utf-8", "replace").strip()
        if status != QProcess.NormalExit:
            self.failed.emit(self.stderr_text or f"{self.argv[0]} crashed")
            return
        if not text:
            self.failed.emit(self.stderr_text or f"{self.argv[0]} produced no output")
            return
        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            self.failed.emit(f"could not parse {self.argv[0]} output: {exc}")
            return
        self.completed.emit(payload, code)


class HelperProcess(_BaseProcess):
    """Stream helper events, updating a :class:`Progress` as they arrive."""

    event = Signal(object)  # core.events.Event
    progress = Signal(object)  # core.events.Progress (live, read-only for slots)
    finished = Signal(object)  # final Progress

    def __init__(
        self, argv: Sequence[str], payload: Mapping[str, object], parent: QObject | None = None
    ) -> None:
        super().__init__(argv, parent)
        self.payload = dict(payload)
        self.progress_state = Progress()
        self._buffer = bytearray()
        self._done = False
        self._process.readyReadStandardOutput.connect(self._read_stdout)
        self._process.finished.connect(self._on_finished)
        self._process.started.connect(self._write_payload)

    def start(self) -> bool:
        return self._start()

    def _write_payload(self) -> None:
        if self._done or self._failed:
            return
        data = json.dumps(self.payload).encode("utf-8") + b"\n"
        self._process.write(data)
        self._process.closeWriteChannel()

    def _read_stdout(self) -> None:
        self._buffer.extend(bytes(self._process.readAllStandardOutput().data()))
        while b"\n" in self._buffer:
            raw, _, rest = self._buffer.partition(b"\n")
            self._buffer = bytearray(rest)
            self._line(raw.decode("utf-8", "replace"))

    def _line(self, raw: str) -> None:
        event = parse_line(raw)
        if event is None:
            return
        self.progress_state.apply(event)
        self.event.emit(event)
        self.progress.emit(self.progress_state)

    def _on_finished(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read_stdout()
        self._flush_stderr()
        if self._buffer:
            raw = bytes(self._buffer).decode("utf-8", "replace")
            self._buffer.clear()
            self._line(raw)
        if self._done or self._failed:
            return
        self._done = True
        if status != QProcess.NormalExit:
            self.progress_state.errors.append(f"{self.argv[0]} terminated unexpectedly")
        if self.progress_state.exit_code is None:
            self.progress_state.exit_code = code
        self.finished.emit(self.progress_state)
