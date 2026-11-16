"""Helper event stream: one JSON object per line, plus a progress state machine.

The helper writes these lines on stdout; the CLI renders them and the GUI maps
them onto widgets. Both need identical interpretation, and neither should
re-implement it, so the parser and the state transitions are pure data here.
Nothing in this module imports Qt or prints anything.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field

RAW = "raw"
UNKNOWN = "unknown"

KNOWN = frozenset(
    {"plan", "phase", "pkg", "log", "replacing", "error", "done", RAW, UNKNOWN}
)

LOG_TAIL = 50


@dataclass(frozen=True)
class Event:
    kind: str
    data: Mapping[str, object] = field(default_factory=dict)

    def get(self, key: str, default: object = None) -> object:
        return self.data.get(key, default)

    @property
    def text(self) -> str:
        """The original line, for ``raw`` and ``unknown`` events."""
        value = self.data.get("line")
        return value if isinstance(value, str) else ""


def parse_line(raw: str) -> Event | None:
    """Parse one helper line.

    Blank lines are ignored (``None``). A line that is not a JSON object is a
    ``raw`` event: the package manager occasionally writes a warning straight to
    the caller should show it, not drop it. A JSON object without a string
    ``event`` field is ``unknown`` rather than silently ignored.
    """
    line = raw.strip()
    if not line:
        return None
    try:
        payload = json.loads(line)
    except json.JSONDecodeError:
        return Event(RAW, {"line": line})
    if not isinstance(payload, dict):
        return Event(RAW, {"line": line})
    kind = payload.get("event")
    if not isinstance(kind, str) or not kind:
        return Event(UNKNOWN, {"line": line, "payload": payload})
    return Event(kind, payload)


def parse_stream(lines: Iterable[str]) -> Iterator[Event]:
    for raw in lines:
        event = parse_line(raw)
        if event is not None:
            yield event


@dataclass
class Progress:
    """Everything the plan/apply view needs, derived only from events."""

    phase: str = ""
    phase_state: str = ""
    current: int = 0
    total: int = 0
    package: str | None = None
    plan_packages: int | None = None
    done: bool = False
    exit_code: int | None = None
    errors: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)

    @property
    def percent(self) -> float:
        if self.total <= 0:
            return 0.0
        return min(100.0, max(0.0, 100.0 * self.current / self.total))

    @property
    def failed(self) -> bool:
        return bool(self.errors) or (self.exit_code not in (None, 0))

    def apply(self, event: Event) -> None:
        if event.kind == "plan":
            packages = event.get("packages")
            if isinstance(packages, int) and not isinstance(packages, bool):
                self.plan_packages = packages
        elif event.kind == "phase":
            name = event.get("name")
            state = event.get("state")
            if isinstance(name, str):
                self.phase = name
            if isinstance(state, str):
                self.phase_state = state
            if name == "install" and state == "start":
                total = event.get("total")
                if isinstance(total, int) and not isinstance(total, bool):
                    self.total = total
                self.current = 0
        elif event.kind == "pkg":
            current = event.get("current")
            total = event.get("total")
            if isinstance(current, int) and not isinstance(current, bool):
                self.current = current
            if isinstance(total, int) and not isinstance(total, bool) and total > 0:
                self.total = total
            name = event.get("name")
            if isinstance(name, str):
                self.package = name
        elif event.kind == "log":
            line = event.get("line")
            if isinstance(line, str):
                self._append(line)
        elif event.kind == "replacing":
            line = event.get("line")
            if isinstance(line, str):
                self._append(f"! {line}")
        elif event.kind == "error":
            code = event.get("code")
            detail = event.get("detail")
            self.errors.append(f"{code or 'error'}: {detail or ''}".strip())
        elif event.kind == "done":
            self.done = True
            exit_code = event.get("exit")
            if isinstance(exit_code, int) and not isinstance(exit_code, bool):
                self.exit_code = exit_code

    def _append(self, line: str) -> None:
        self.log.append(line)
        if len(self.log) > LOG_TAIL:
            del self.log[: len(self.log) - LOG_TAIL]
