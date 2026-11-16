"""Command-line interface.

The CLI is the reference implementation of every operation; the GUI is a shell
around the same core. Anything that needs root is delegated to ``deswitch-helper``
via pkexec, never executed from here.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from deswitch import __version__
from deswitch.commands import helper_argv, pkexec_available
from deswitch.core import apps as apps_mod
from deswitch.core import events
from deswitch.core import overrides as overrides_mod
from deswitch.core import probe as probe_mod
from deswitch.core.detect import System, detect
from deswitch.core.pkg import PackageManager, PackageManagerError, for_system, human_bytes
from deswitch.core.plan import Plan, PlanError, build_plan
from deswitch.core.profiles import (
    DEFAULT_TIER,
    TIERS,
    Profile,
    ProfileError,
    load,
    load_all,
)
from deswitch.helper.apply import snapshot_argv
from deswitch.helper.state import (
    State,
    StateError,
    removal_candidates,
    shared_packages,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deswitch",
        description="Install and switch desktop environments on Arch Linux and Debian.",
    )
    parser.add_argument("--version", action="version", version=f"deswitch {__version__}")
    sub = parser.add_subparsers(dest="command")

    detect_parser = sub.add_parser("detect", help="report what deswitch sees on this system")
    detect_parser.add_argument(
        "--json", action="store_true", help="print a machine-readable report"
    )
    detect_parser.set_defaults(handler=cmd_detect)

    probe_parser = sub.add_parser("probe", help="check which launchers honour OnlyShowIn")
    probe_parser.add_argument("--clean", action="store_true", help="remove the probe entries")
    probe_parser.add_argument("--dir", help="applications dir to write into (default: user)")
    probe_parser.set_defaults(handler=cmd_probe)

    plan_parser = sub.add_parser("plan", help="resolve a profile without installing anything")
    plan_parser.add_argument("profile", help="profile id, e.g. kde")
    _add_tier(plan_parser)
    plan_parser.add_argument("--json", action="store_true", help="print the plan artifact")
    plan_parser.add_argument(
        "--no-dm", action="store_true", help="do not install or enable a display manager"
    )
    plan_parser.set_defaults(handler=cmd_plan)

    install_parser = sub.add_parser("install", help="install a desktop environment")
    install_parser.add_argument("profile", help="profile id, e.g. kde")
    _add_tier(install_parser)
    install_parser.add_argument("--dry-run", action="store_true", help="show what would run")
    install_parser.add_argument("--json", action="store_true", help="print the plan artifact")
    install_parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    install_parser.add_argument(
        "--no-dm", action="store_true", help="do not install or enable a display manager"
    )
    install_parser.add_argument(
        "--no-snapshot", action="store_true", help="skip the pre-install snapshot"
    )
    install_parser.set_defaults(handler=cmd_install)

    remove_parser = sub.add_parser("remove", help="remove a profile deswitch installed")
    remove_parser.add_argument("profile", help="profile id, e.g. kde")
    remove_parser.add_argument("--dry-run", action="store_true", help="show what would run")
    remove_parser.add_argument(
        "--json", action="store_true", help="print a machine-readable removal preview"
    )
    remove_parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    remove_parser.set_defaults(handler=cmd_remove)

    status_parser = sub.add_parser("status", help="show installed profiles and drift")
    status_parser.add_argument(
        "--json", action="store_true", help="print a machine-readable status report"
    )
    status_parser.set_defaults(handler=cmd_status)

    apps_parser = sub.add_parser("apps", help="app visibility (OnlyShowIn overrides)")
    apps_sub = apps_parser.add_subparsers(dest="apps_command")
    sync_parser = apps_sub.add_parser("sync", help="write/refresh visibility overrides")
    sync_parser.add_argument("--dry-run", action="store_true", help="show what would change")
    sync_parser.add_argument("--json", action="store_true", help="print a machine-readable report")
    sync_parser.set_defaults(handler=cmd_apps_sync)
    undo_parser = apps_sub.add_parser("undo", help="remove the overrides deswitch wrote")
    undo_parser.add_argument(
        "--force", action="store_true", help="also remove files edited since deswitch wrote them"
    )
    undo_parser.add_argument("--json", action="store_true", help="print a machine-readable report")
    undo_parser.set_defaults(handler=cmd_apps_undo)
    apps_parser.set_defaults(handler=lambda _args: _apps_usage(apps_parser))

    return parser


def _add_tier(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--tier", default=DEFAULT_TIER, choices=TIERS)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return EXIT_USAGE
    try:
        return int(handler(args))
    except (ProfileError, PlanError, PackageManagerError, overrides_mod.OverrideError) as exc:
        print(f"deswitch: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"deswitch: {exc}", file=sys.stderr)
        return EXIT_ERROR


# -- commands --------------------------------------------------------------


def cmd_detect(args: argparse.Namespace) -> int:
    system = detect()
    if args.json:
        print(json.dumps(_system_json(system), indent=2))
        return EXIT_OK
    _print_system(system)
    return EXIT_OK


def cmd_probe(args: argparse.Namespace) -> int:
    target = Path(args.dir) if args.dir else None
    if args.clean:
        removed = probe_mod.clean(target)
        if not removed:
            print("no probe entries found")
            return EXIT_OK
        for path in removed:
            print(f"removed {path}")
        return EXIT_OK

    written = probe_mod.write(target)
    print(f"wrote {len(written)} probe entries:")
    for path in written:
        print(f"  {path}")
    print()
    print("Check each surface and record what you see:")
    for item in probe_mod.CHECKLIST:
        print(f"  [ ] {item}")
    print()
    print("Expected: 'always' visible everywhere; 'KDE only' only in Plasma;")
    print("'GNOME only' only in GNOME.")
    print("Clean up with: deswitch probe --clean")
    return EXIT_OK


def cmd_plan(args: argparse.Namespace) -> int:
    profile = load(args.profile)
    system = detect()
    manager = _package_manager()
    if not manager.is_available():
        print(f"deswitch: {manager.binary} not found", file=sys.stderr)
        return EXIT_ERROR
    plan = build_plan(
        profile,
        args.tier,
        system,
        manager,
        dm_request="none" if args.no_dm else "auto",
    )
    if args.json:
        print(json.dumps(plan.to_json(), indent=2))
        return EXIT_OK
    _print_plan(plan, profile, system)
    return EXIT_OK


def cmd_install(args: argparse.Namespace) -> int:
    profile = load(args.profile)
    system = detect()
    manager = _package_manager()
    if not manager.is_available():
        print(f"deswitch: {manager.binary} not found", file=sys.stderr)
        return EXIT_ERROR

    plan = build_plan(
        profile,
        args.tier,
        system,
        manager,
        dm_request="none" if args.no_dm else "auto",
    )
    if args.json:
        print(json.dumps(plan.to_json(), indent=2))
        return EXIT_OK

    _print_plan(plan, profile, system)

    if args.dry_run:
        _print_dry_run(plan, no_snapshot=args.no_snapshot)
        return EXIT_OK

    if plan.is_noop:
        state = _load_state()
        entry = state.get(plan.profile) if state else None
        if entry is not None and entry.status == "complete":
            print("\nalready installed; nothing to do.")
            return EXIT_OK

    if not _require_pkexec():
        return EXIT_ERROR

    if not args.yes and not _confirm("\ncontinue?"):
        print("aborted")
        return EXIT_ERROR

    extra = ["--no-snapshot"] if args.no_snapshot else []
    return _elevate("apply", plan.to_json(), extra)


def cmd_remove(args: argparse.Namespace) -> int:
    state = _load_state()
    if state is None:
        return EXIT_ERROR
    entry = state.get(args.profile)
    if entry is None or entry.status == "removed":
        print(f"deswitch: profile {args.profile!r} is not installed", file=sys.stderr)
        return EXIT_ERROR

    candidates = removal_candidates(state, args.profile)
    shared = shared_packages(state, args.profile)
    manager = _package_manager()
    orphans = manager.orphans() if manager.is_available() else ()

    if args.json:
        print(
            json.dumps(
                {
                    "version": 1,
                    "profile": args.profile,
                    "tier": entry.tier,
                    "status": entry.status,
                    "packages": list(candidates),
                    "shared": list(shared),
                    "orphans": list(orphans),
                },
                indent=2,
            )
        )
        return EXIT_OK

    print(f"profile       {args.profile} (tier {entry.tier}, status {entry.status})")
    print(f"would remove  {len(candidates)} packages")
    for name in candidates:
        print(f"  - {name}")
    if shared:
        print(f"kept          {len(shared)} shared with another profile: {', '.join(shared)}")
    if orphans:
        preview = ", ".join(orphans[:10]) + (" ..." if len(orphans) > 10 else "")
        print(f"orphans       {len(orphans)} (the package manager removes them too): {preview}")

    if args.dry_run:
        print("\nwould run (as root):")
        if candidates:
            print("  " + shlex.join(manager.remove_argv(candidates)))
        else:
            print("  (nothing to remove; state only)")
        return EXIT_OK

    if not _require_pkexec():
        return EXIT_ERROR

    if not args.yes and not _confirm("\ncontinue?"):
        print("aborted")
        return EXIT_ERROR

    return _elevate(
        "remove",
        {
            "plan_version": 1,
            "profile": args.profile,
            "package_manager": manager.id,
            "packages": list(candidates),
        },
    )


def cmd_status(args: argparse.Namespace) -> int:
    state = _load_state()
    system = detect()
    profiles = load_all()
    installed = _installed_packages(state)

    if state is None:
        return EXIT_ERROR

    if args.json:
        print(json.dumps(_status_json(state, system, profiles, installed), indent=2))
        return EXIT_OK

    print(f"{'profile':<10} {'status':<12} {'tier':<12} {'added':>5} {'drift':>5} session")
    if not state.profiles:
        print("           (nothing installed by deswitch yet)")
    for profile_id in sorted(profiles):
        profile = profiles[profile_id]
        entry = state.get(profile_id)
        session = "yes" if system.has_session(profile.desktop_token) else "no"
        if entry is None:
            print(f"{profile_id:<10} {'-':<12} {'-':<12} {'-':>5} {'-':>5} {session}")
            continue
        drift = [] if entry.status == "removed" else [
            name for name in entry.added if name not in installed
        ]
        print(
            f"{profile_id:<10} {entry.status:<12} {entry.tier:<12} "
            f"{len(entry.added):>5} {len(drift):>5} {session}"
        )
        if drift:
            shown = ", ".join(drift[:8]) + (" ..." if len(drift) > 8 else "")
            print(f"           missing since install: {shown}")
        if entry.status == "in_progress":
            print("           transaction did not finish; see " + (entry.log or "the log"))
        if entry.status == "incomplete":
            print("           last transaction failed; see " + (entry.log or "the log"))
    return EXIT_OK


def _status_json(
    state: State, system: System, profiles: Mapping[str, Profile], installed: frozenset[str]
) -> dict[str, object]:
    rows: list[dict[str, object]] = []
    for profile_id in sorted(profiles):
        profile = profiles[profile_id]
        entry = state.get(profile_id)
        row: dict[str, object] = {
            "id": profile_id,
            "name": profile.name,
            "desktop_token": profile.desktop_token,
            "session": system.has_session(profile.desktop_token),
            "installed": entry is not None and entry.status != "removed",
        }
        if entry is not None:
            drift = (
                []
                if entry.status == "removed"
                else [name for name in entry.added if name not in installed]
            )
            row.update(
                {
                    "status": entry.status,
                    "tier": entry.tier,
                    "added": len(entry.added),
                    "drift": drift,
                    "log": entry.log,
                    "installed_at": entry.installed_at,
                    "display_manager": entry.display_manager,
                }
            )
        rows.append(row)
    return {"version": 1, "profiles": rows}


def cmd_apps_sync(args: argparse.Namespace) -> int:
    profiles = load_all()
    state = _state_for_apps()
    installed = _installed_profiles(state)

    index = apps_mod.build_index(apps_mod.xdg_data_dirs())
    package_owners = _package_owners(index) if installed else {}
    ownership = apps_mod.ownership_map(
        index,
        profiles,
        _profile_packages(state) if state is not None else None,
        package_owners,
    )

    try:
        manifest = overrides_mod.Manifest.read()
    except overrides_mod.OverrideError as exc:
        print(f"deswitch: {exc}", file=sys.stderr)
        return EXIT_ERROR

    report = overrides_mod.sync(
        index=index,
        ownership=ownership,
        profiles=profiles,
        installed=installed,
        manifest=manifest,
        dry_run=args.dry_run,
    )
    if args.json:
        print(json.dumps(report.to_json(), indent=2))
    else:
        _print_change_report("apps sync", report, dry_run=args.dry_run)
        if report.refresh_missing:
            print(
                "deswitch: update-desktop-database not found; launchers may need a re-login",
                file=sys.stderr,
            )
    return EXIT_ERROR if report.has_conflicts else EXIT_OK


def cmd_apps_undo(args: argparse.Namespace) -> int:
    try:
        manifest = overrides_mod.Manifest.read()
    except overrides_mod.OverrideError as exc:
        print(f"deswitch: {exc}", file=sys.stderr)
        return EXIT_ERROR

    report = overrides_mod.undo(manifest=manifest, force=args.force)
    if args.json:
        print(json.dumps(report.to_json(), indent=2))
    else:
        _print_change_report("apps undo", report)
    if report.refresh_missing:
        print(
            "deswitch: update-desktop-database not found; launchers may need a re-login",
            file=sys.stderr,
        )
    return EXIT_ERROR if report.has_conflicts else EXIT_OK


# -- elevation -------------------------------------------------------------

_PKEXEC_MISSING = (
    "deswitch: pkexec not found; install polkit so polkit can prompt, or run "
    "deswitch-helper as root (the VM-only sudo fallback is described in runVM.md)."
)


def _require_pkexec() -> bool:
    """Fail before the confirmation prompt when pkexec cannot be run at all."""
    if pkexec_available():
        return True
    print(_PKEXEC_MISSING, file=sys.stderr)
    return False


def _elevate(verb: str, payload: Mapping[str, object], extra: Sequence[str] = ()) -> int:
    """Run the helper through pkexec, passing the request in a temporary file.

    The helper can already read ``--plan FILE``. Keeping the JSON off stdin is
    what lets pkexec's text agent use the terminal when no graphical polkit
    agent is available (for example, over SSH). A graphical session keeps using
    its seat agent; a text session gets a short-lived ``pkttyagent``.
    """
    plan_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            prefix="deswitch-request-",
            suffix=".json",
            delete=False,
        ) as request:
            plan_path = request.name
            json.dump(payload, request)
        agent = _start_text_agent()
        try:
            return _stream([*helper_argv(verb), *extra, "--plan", plan_path])
        finally:
            _stop_text_agent(agent)
    finally:
        if plan_path is not None:
            Path(plan_path).unlink(missing_ok=True)


def _text_agent_argv() -> list[str] | None:
    """Use a text agent only where no graphical polkit agent can exist."""
    if not sys.stdin.isatty():
        return None
    if not os.environ.get("SSH_TTY") and (
        os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")
    ):
        return None
    tool = shutil.which("pkttyagent")
    if tool is None:
        return None
    return [tool, "--process", str(os.getpid())]


def _start_text_agent() -> subprocess.Popen | None:
    argv = _text_agent_argv()
    if argv is None:
        return None
    try:
        agent = subprocess.Popen(argv, stdin=None, stdout=None, stderr=None)
    except OSError:
        return None
    time.sleep(0.5)
    if agent.poll() is not None:
        return None
    return agent


def _stop_text_agent(agent: subprocess.Popen | None) -> None:
    if agent is None:
        return
    agent.terminate()
    try:
        agent.wait(timeout=5)
    except subprocess.TimeoutExpired:
        agent.kill()
        agent.wait()


def _stream(argv: Sequence[str]) -> int:
    try:
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errors:
            process = subprocess.Popen(
                list(argv),
                # Inherit the terminal: pkexec needs it for its text agent.
                stdin=None,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
            )
            assert process.stdout is not None
            for line in process.stdout:
                _render(line)
            code = process.wait()
            errors.seek(0)
            stderr = errors.read()
    except OSError as exc:
        if argv[0] == "pkexec" and isinstance(exc, FileNotFoundError):
            print(_PKEXEC_MISSING, file=sys.stderr)
        else:
            print(f"deswitch: cannot run {argv[0]}: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if stderr.strip():
        print(stderr.strip(), file=sys.stderr)
    if code != 0:
        hint = _polkit_hint(stderr)
        if hint is not None:
            print(f"deswitch: {hint}", file=sys.stderr)
    return code


def _polkit_hint(stderr: str) -> str | None:
    lowered = stderr.lower()
    if "setuid" in lowered or "incorrect permissions" in lowered:
        return (
            "polkit could not authenticate because its agent helper is not "
            "usable. On a system that installed polkit while booted, start "
            "`polkit-agent-helper.socket` (or reboot); if it persists, "
            "reinstall polkit."
        )
    if "not authorized" in lowered:
        return (
            "polkit denied the request. The packaged action allows only the "
            "active seat session; run from the graphical session, or use sudo "
            "for the test VM. A text agent only helps when the policy permits it."
        )
    if "authentication agent" in lowered or "/dev/tty" in lowered:
        return (
            "no polkit agent could prompt; run from the graphical session, or "
            "start a text agent with `pkttyagent --process $$`."
        )
    return None


def _render(raw: str) -> None:
    event = events.parse_line(raw)
    if event is None:
        return
    if event.kind in (events.RAW, events.UNKNOWN):
        print(f"  {event.text}")
        return

    kind = event.kind
    if kind == "phase":
        name = event.get("name")
        state = event.get("state")
        detail = ""
        if name == "snapshot" and state == "ok" and event.get("id"):
            detail = f" (id {event.get('id')})"
        elif name == "snapshot" and state == "skipped":
            detail = f" ({event.get('reason')})"
        elif name == "display_manager" and state == "kept":
            detail = f" ({event.get('existing')})"
        print(f"[{name}] {state}{detail}")
    elif kind == "pkg":
        print(f"  [{event.get('current')}/{event.get('total')}] {event.get('name')}")
    elif kind == "log":
        print(f"  | {event.get('line')}")
    elif kind == "error":
        print(f"error: {event.get('code')}: {event.get('detail')}", file=sys.stderr)
    elif kind == "replacing":
        print(f"  ! {event.get('line')}")
    elif kind == "done":
        print("done")


# -- output helpers --------------------------------------------------------


def _print_plan(plan: Plan, profile: Profile, system: System) -> None:
    summary = f"{len(plan.packages)} packages, {human_bytes(plan.download_bytes)} download"
    if plan.previously_present:
        summary += f"; {len(plan.previously_present)} already present"
    print(f"profile       {profile.name} ({profile.id})")
    print(f"tier          {plan.tier}")
    print(f"to install    {summary}")
    print(f"session       {_session_status(profile, system)}")
    print(f"snapshot      {_snapshot_summary(plan, system)}")

    display_manager = plan.display_manager
    if display_manager.existing:
        print(f"display mgr   {display_manager.existing} (kept, never changed)")
        if display_manager.reason:
            print(f"              {display_manager.reason}")
    elif display_manager.action == "install" and display_manager.enable:
        print(f"display mgr   none found; would install and enable {display_manager.enable}")
    elif display_manager.action == "enable" and display_manager.enable:
        print(f"display mgr   none found; would enable installed {display_manager.enable}")
    else:
        print("display mgr   none found; no display manager would be enabled")
        if display_manager.reason:
            print(f"              {display_manager.reason}")
    if plan.excluded:
        print(f"excluded      {', '.join(plan.excluded)} (foreign display manager)")
    for warning in plan.warnings:
        print(f"warning       {warning}")


def _snapshot_summary(plan: Plan, system: System) -> str:
    if not plan.snapshot.requested:
        return f"unavailable ({system.root_fs or 'unknown'} root, no snapshot tool)"
    where = f", config {plan.snapshot.config}" if plan.snapshot.config else ""
    return f"{plan.snapshot.tool}{where} (automatic)"


def _print_dry_run(plan: Plan, *, no_snapshot: bool) -> None:
    manager = _package_manager()
    print("\nwould run (as root):")
    if plan.snapshot.requested and not no_snapshot:
        print("  " + shlex.join(snapshot_argv(plan.snapshot, plan.profile)))
    if plan.packages:
        print("  " + shlex.join(manager.install_argv(plan.packages)))
    if plan.display_manager.enable:
        print(f"  systemctl enable {plan.display_manager.enable}.service")
    print("  " + shlex.join(helper_argv("apply")) + "  (plan via --plan FILE)")


def _session_status(profile: Profile, system: System) -> str:
    if system.has_session(profile.desktop_token):
        return f"{profile.desktop_token} session already present"
    return f"{profile.desktop_token} session not present yet"


def _backend_name(system: System) -> str | None:
    try:
        return for_system(system).id
    except PackageManagerError:
        return None


def _system_json(system: System) -> dict[str, object]:
    """The same facts ``_print_system`` shows, for the GUI header.

    Session paths and launcher names are included because the GUI shows the
    same "what does deswitch see" picture; nothing here is policy.
    """
    return {
        "version": 1,
        "os": {
            "id": system.os_id,
            "name": system.os_name,
            "family": list(system.family),
            "arch": system.is_arch_family,
        },
        "user": system.user,
        "host": system.host,
        "kernel": system.kernel,
        "package_manager": _backend_name(system),
        "current_desktop": system.current_desktop,
        "display_manager": system.display_manager,
        "display_manager_broken": system.display_manager_broken,
        "root_fs": system.root_fs,
        "snapshot_tools": list(system.snapshot_tools),
        "polkit_agent": system.polkit_agent,
        "launchers": list(system.launchers),
        "sessions": {token: list(paths) for token, paths in sorted(system.sessions.items())},
        "unidentified_sessions": list(system.unidentified_sessions),
    }


def _print_system(system: System) -> None:
    family = ", ".join(system.family) or "unknown"
    print(f"os              {system.os_id} ({family})")
    print(f"package manager {_backend_name(system) or 'unsupported'}")
    print(f"root fs         {system.root_fs or 'unknown'}")
    manager = system.display_manager or "none detected"
    if system.display_manager_broken:
        manager += " (broken symlink)"
    print(f"display manager {manager}")
    print(f"polkit agent    {system.polkit_agent or 'none detected'}")
    print(f"current desktop {system.current_desktop or 'unset'}")
    print(f"launchers       {', '.join(system.launchers) or 'none detected'}")
    print(f"snapshots       {', '.join(system.snapshot_tools) or 'none detected'}")
    print(f"profiles        {', '.join(sorted(load_all()))}")
    print("sessions")
    if not system.sessions:
        print("  none")
    for token, paths in sorted(system.sessions.items()):
        for path in paths:
            print(f"  {token:<10} {path}")
    if system.unidentified_sessions:
        print("sessions without DesktopNames")
        for path in system.unidentified_sessions:
            print(f"  {path}")


# -- small utilities -------------------------------------------------------


def _package_manager() -> PackageManager:
    """The backend selected from /etc/os-release (a test seam)."""
    return for_system(detect())


def _state_for_apps() -> State | None:
    """Root state, or ``None`` when unreadable.

    ``apps sync`` still works without it: curated ``apps.owns`` rules are enough
    to write overrides, and the package-ownership fallback is simply unavailable.
    """
    try:
        return State.read()
    except StateError as exc:
        print(
            f"deswitch: warning: {exc}; app ownership falls back to curated rules",
            file=sys.stderr,
        )
        return None


def _installed_profiles(state: State | None) -> set[str] | None:
    if state is None:
        return None
    return {
        profile_id
        for profile_id, entry in state.profiles.items()
        if entry.status != "removed"
    }


def _profile_packages(state: State) -> dict[str, frozenset[str]]:
    installed = _installed_profiles(state) or set()
    return {
        profile_id: frozenset(
            (*state.profiles[profile_id].added, *state.profiles[profile_id].previously_present)
        )
        for profile_id in installed
    }


def _package_owners(index: dict[str, Path]) -> dict[Path, str]:
    manager = _package_manager()
    if not manager.is_available() or not index:
        return {}
    try:
        return dict(manager.owners(list(index.values())))
    except PackageManagerError as exc:
        print(f"deswitch: warning: package ownership unavailable: {exc}", file=sys.stderr)
        return {}


def _print_change_report(
    title: str,
    report: overrides_mod.SyncReport | overrides_mod.UndoReport,
    *,
    dry_run: bool = False,
) -> None:
    counts = {
        action: report.count(action)
        for action in (overrides_mod.WRITE, overrides_mod.REMOVE, overrides_mod.SKIP,
                       overrides_mod.CONFLICT)
    }
    print(
        f"{title}: {counts[overrides_mod.WRITE]} written, "
        f"{counts[overrides_mod.REMOVE]} removed, "
        f"{counts[overrides_mod.SKIP]} skipped, "
        f"{counts[overrides_mod.CONFLICT]} conflicts"
    )
    if dry_run:
        print("(dry run: nothing was changed)")
    for change in report.changes:
        line = f"  {change.action:<8} {change.kind:<8} {change.name}"
        if change.reason:
            line += f"  {change.reason}"
        print(line)


def _apps_usage(parser: argparse.ArgumentParser) -> int:
    parser.print_usage(sys.stderr)
    print("deswitch: specify 'apps sync' or 'apps undo'", file=sys.stderr)
    return EXIT_USAGE


def _load_state() -> State | None:
    try:
        return State.read()
    except StateError as exc:
        print(f"deswitch: {exc}", file=sys.stderr)
        return None


def _installed_packages(state: State | None) -> frozenset[str]:
    if state is None or not state.profiles:
        return frozenset()
    names = sorted({name for entry in state.profiles.values() for name in entry.added})
    manager = _package_manager()
    if not manager.is_available():
        # Without a usable package manager we cannot detect drift; assume
        # everything is present.
        return frozenset(names)
    return manager.installed(names)


def _confirm(question: str) -> bool:
    if not sys.stdin.isatty():
        print("deswitch: refusing to proceed without a terminal; pass --yes", file=sys.stderr)
        return False
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
