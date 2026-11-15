"""GUI entry point (``deswitch-gui`` / ``python -m deswitch.gui``).

PySide6 is an optional extra, so this module must stay importable without it:
importing :mod:`deswitch.gui.window` pulls Qt in at module level, which would
turn a missing optional dependency into a traceback instead of the package hint.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    try:
        import PySide6  # noqa: F401
    except ImportError:
        print(
            "deswitch: PySide6 not installed (pacman -S pyside6, or pip install 'deswitch[gui]')",
            file=sys.stderr,
        )
        return 1
    from deswitch.gui.window import main as run

    return run(argv)


if __name__ == "__main__":
    sys.exit(main())
