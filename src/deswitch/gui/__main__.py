"""GUI shell (PySide6).

Deliberately a stub: the model layer is the CLI/core, and the GUI is wired up in
a later step. Long-running work will use QProcess, not threads (see
docs/architecture.md).
"""

from __future__ import annotations

import sys


def main() -> int:
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print(
            "deswitch: PySide6 not installed (pacman -S pyside6, or pip install 'deswitch[gui]')",
            file=sys.stderr,
        )
        return 1
    print("deswitch: the GUI is not implemented yet; use the CLI for now", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
