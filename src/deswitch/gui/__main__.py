"""GUI entry point (``deswitch-gui`` / ``python -m deswitch.gui``)."""

from __future__ import annotations

import sys

from deswitch.gui.window import main

if __name__ == "__main__":
    sys.exit(main())
