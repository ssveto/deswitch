"""Privileged entrypoint.

Invoked as ``pkexec /usr/bin/deswitch-helper apply`` (or, during development,
``pkexec /path/to/.venv/bin/python -m deswitch.helper apply``). Rules:

* never import Qt, never import ``deswitch.gui``;
* emit newline-delimited JSON on stdout, one object per line, nothing else;
* be idempotent and resumable — the package manager can fail halfway through a
  transaction.

Both subcommands read a JSON request from stdin (or ``--plan FILE``).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence

from deswitch.core.plan import Plan, PlanError
from deswitch.helper.apply import Applier
from deswitch.helper.events import make_emitter
from deswitch.helper.remove import RemoveError, Remover, parse_request


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deswitch-helper",
        description="deswitch privileged helper (JSON on stdin, JSON lines on stdout)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    apply_parser = sub.add_parser("apply", help="install a plan")
    apply_parser.add_argument("--no-snapshot", action="store_true")
    apply_parser.add_argument("--plan", help="read the request from FILE instead of stdin")

    remove_parser = sub.add_parser("remove", help="remove a recorded profile")
    remove_parser.add_argument("--plan", help="read the request from FILE instead of stdin")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    emit = make_emitter()

    # The packaged helper is executable by everyone but only useful as root.
    # Refusing early keeps a direct invocation from reaching the package manager
    # or the state file with the wrong privileges.
    if os.geteuid() != 0:
        emit(
            {
                "event": "error",
                "code": "not_root",
                "detail": "deswitch-helper must run as root (pkexec deswitch-helper)",
            }
        )
        return 2

    try:
        payload = _read_request(args.plan)
    except (OSError, json.JSONDecodeError) as exc:
        emit({"event": "error", "code": "bad_request", "detail": str(exc)})
        return 2

    try:
        if args.command == "apply":
            plan = Plan.from_json(payload)
            return Applier(plan, emit=emit, snapshot_enabled=not args.no_snapshot).run()
        profile, packages, backend = parse_request(payload)
        return Remover(profile, packages, backend=backend, emit=emit).run()
    except (PlanError, RemoveError) as exc:
        emit({"event": "error", "code": "invalid_request", "detail": str(exc)})
        return 2


def _read_request(path: str | None) -> object:
    if path and path != "-":
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    return json.load(sys.stdin)


if __name__ == "__main__":
    raise SystemExit(main())
