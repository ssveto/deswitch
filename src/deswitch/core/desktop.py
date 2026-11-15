"""Byte-preserving desktop-entry reader/writer.

deswitch only needs to read a key and rewrite a key, but it must not damage
anything else in the file: a user override shadows the system entry wholesale
(same desktop file ID, ``$XDG_DATA_HOME`` wins over ``$XDG_DATA_DIRS``), so a
dropped line is a line the user loses. Hence surgical line edits rather than
parse-and-reserialise.

The original text is kept verbatim. That matters for CRLF files, files without a
final newline, and the rare entry that starts with a UTF-8 BOM: normalising any
of those changes bytes the user did not ask us to change.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from deswitch.core.fs import atomic_write_text, xdg_data_home

DEFAULT_GROUP = "Desktop Entry"

GROUP_RE = re.compile(r"^\[(?P<name>[^\]]+)\]\s*$")
KEY_RE = re.compile(r"^(?P<key>[A-Za-z0-9-]+)(?P<locale>\[[^\]]*\])?\s*=\s*(?P<value>.*)$")
NEWLINE_RE = re.compile(r"(\r\n|\n|\r)$")


def split_list(value: str | None) -> list[str]:
    """Split a semicolon-separated desktop-entry list value."""
    if not value:
        return []
    return [item.strip() for item in value.split(";") if item.strip()]


def join_list(items: list[str] | tuple[str, ...]) -> str:
    """Render a semicolon-separated list; the trailing ``;`` is required."""
    return "".join(f"{item};" for item in items)


def user_applications_dir() -> Path:
    return xdg_data_home() / "applications"


def desktop_id(path: Path, data_dirs: tuple[Path, ...]) -> str:
    """Return the desktop file ID for ``path``: its path relative to a data dir,
    minus the ``applications/`` prefix, with ``/`` turned into ``-``.

    Paths are made absolute lexically but are *not* resolved through symlinks: a
    desktop file ID is based on where the entry lives in the data dir, not where
    a symlink happens to point. Resolving would turn
    ``applications/sub/foo.desktop -> /opt/foo.desktop`` into ``foo.desktop``
    instead of the correct ``sub-foo.desktop``.
    """
    absolute = Path(os.path.abspath(os.fspath(path)))
    for directory in data_dirs:
        base = Path(os.path.abspath(os.fspath(directory)))
        try:
            relative = absolute.relative_to(base)
        except ValueError:
            continue
        parts = relative.parts
        if len(parts) >= 2 and parts[0] == "applications":
            return "-".join(parts[1:])
    return absolute.name


@dataclass(frozen=True)
class Entry:
    """A desktop entry kept as its original text."""

    raw: str

    @classmethod
    def from_text(cls, text: str) -> Entry:
        return cls(text)

    @classmethod
    def read(cls, path: Path) -> Entry:
        # read_bytes, not read_text: text mode translates CRLF to LF, which
        # would silently break the byte-preserving guarantee.
        return cls(Path(path).read_bytes().decode("utf-8"))

    def text(self) -> str:
        return self.raw

    def write(self, path: Path) -> Path:
        return atomic_write_text(Path(path), self.raw)

    # -- raw line helpers --------------------------------------------------

    def _raw_lines(self) -> list[str]:
        return self.raw.splitlines(keepends=True)

    @staticmethod
    def _bare(line: str) -> str:
        return line.rstrip("\r\n")

    @staticmethod
    def _ending(line: str) -> str:
        match = NEWLINE_RE.search(line)
        return match.group(1) if match else ""

    def _logical_lines(self) -> list[str]:
        lines: list[str] = []
        for index, line in enumerate(self._raw_lines()):
            bare = self._bare(line)
            if index == 0:
                bare = bare.removeprefix("\ufeff")
            lines.append(bare)
        return lines

    def _newline(self) -> str:
        for line in self._raw_lines():
            ending = self._ending(line)
            if ending:
                return ending
        return "\n"

    @property
    def lines(self) -> tuple[str, ...]:
        """Logical lines, without terminators or a leading BOM."""
        return tuple(self._logical_lines())

    # -- editing -----------------------------------------------------------

    @staticmethod
    def _group_range(lines: list[str], group: str) -> tuple[int, int] | None:
        """Return ``[start, end)`` line indices of ``group``'s body, header included."""
        start: int | None = None
        for index, line in enumerate(lines):
            match = GROUP_RE.match(line)
            if match is None:
                continue
            if start is not None:
                return start, index
            if match.group("name") == group:
                start = index
        if start is not None:
            return start, len(lines)
        return None

    def get(self, key: str, group: str = DEFAULT_GROUP) -> str | None:
        lines = self._logical_lines()
        span = self._group_range(lines, group)
        if span is None:
            return None
        start, end = span
        for line in lines[start + 1 : end]:
            match = KEY_RE.match(line)
            if match and match.group("key") == key and match.group("locale") is None:
                return match.group("value").strip()
        return None

    def set(self, key: str, value: str, group: str = DEFAULT_GROUP) -> Entry:
        raw = self._raw_lines()
        lines = self._logical_lines()
        newline = self._newline()
        span = self._group_range(lines, group)

        if span is None:
            if raw and not self._ending(raw[-1]):
                raw[-1] += newline
            if raw and self._bare(raw[-1]).strip():
                raw.append(newline)
            raw.extend([f"[{group}]{newline}", f"{key}={value}{newline}"])
            return Entry("".join(raw))

        start, end = span
        matches = [
            index
            for index in range(start + 1, end)
            if (match := KEY_RE.match(lines[index]))
            and match.group("key") == key
            and match.group("locale") is None
        ]
        if matches:
            first = matches[0]
            raw[first] = f"{key}={value}" + self._ending(raw[first])
            for index in reversed(matches[1:]):
                del raw[index]
            return Entry("".join(raw))

        insert_at = end
        while insert_at > start + 1 and not lines[insert_at - 1].strip():
            insert_at -= 1
        if insert_at == len(raw) and raw and not self._ending(raw[-1]):
            raw[-1] += newline
        raw.insert(insert_at, f"{key}={value}{newline}")
        return Entry("".join(raw))

    def count(self, key: str, group: str = DEFAULT_GROUP) -> int:
        """Number of non-localized ``key`` lines in ``group``.

        The desktop-entry spec says a key must not appear twice. A duplicated
        visibility directive therefore means the file is packager-controlled in
        a way deswitch cannot reason about, so the caller skips it rather than
        guessing which line wins.
        """
        lines = self._logical_lines()
        span = self._group_range(lines, group)
        if span is None:
            return 0
        start, end = span
        return sum(
            1
            for index in range(start + 1, end)
            if (match := KEY_RE.match(lines[index]))
            and match.group("key") == key
            and match.group("locale") is None
        )

    def unset(self, key: str, group: str = DEFAULT_GROUP) -> Entry:
        raw = self._raw_lines()
        lines = self._logical_lines()
        span = self._group_range(lines, group)
        if span is None:
            return self
        start, end = span
        kept = [
            line
            for index, line in enumerate(raw)
            if not (
                start < index < end
                and (match := KEY_RE.match(lines[index]))
                and match.group("key") == key
                and match.group("locale") is None
            )
        ]
        return Entry("".join(kept))

    # -- convenience views -------------------------------------------------

    @property
    def name(self) -> str | None:
        return self.get("Name")

    @property
    def categories(self) -> list[str]:
        return split_list(self.get("Categories"))

    @property
    def only_show_in(self) -> list[str]:
        return split_list(self.get("OnlyShowIn"))

    @property
    def not_show_in(self) -> list[str]:
        return split_list(self.get("NotShowIn"))

    @property
    def is_hidden(self) -> bool:
        """True when the entry is Hidden or NoDisplay — i.e. already invisible."""
        for key in ("Hidden", "NoDisplay"):
            if (self.get(key) or "").strip().lower() == "true":
                return True
        return False
