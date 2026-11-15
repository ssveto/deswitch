# Architecture

Decisions locked 2026-11-15. Each row is a decision that is expensive to reverse
later, so the *why* is recorded next to it.

## Goal

Let one Arch user install several desktop environments, choose between them at
the login screen, and uninstall one cleanly afterwards — with a GUI, and with
the same operations reachable from a CLI.

## Non-goals

- Not an installer (that is `archinstall`). deswitch assumes a working Arch
  system with a bootloader, a kernel and a user.
- Not a dotfile manager. It does not template, sync or version anyone's config.
- Not a distro-agnostic package frontend. The package manager is abstracted so a
  second backend is possible, not so that one is implemented now.

## Decisions

| # | Decision | Choice | Why | Revisit if |
|---|---|---|---|---|
| 1 | Account model | **One user, multiple sessions** | Full config isolation per DE costs a user account, disk, and a `chown`-everything step. Config dirs are already namespaced (`~/.config/kdeglobals` vs `~/.config/hypr/`), so accounts buy almost nothing. | A DE corrupts shared config on a regular basis |
| 2 | Qt binding | **PySide6** | LGPL instead of GPL-for-distribution, official Qt backing. | — |
| 3 | Structure | `core` (stdlib only) / `helper` (root) / `gui` (Qt) | The root code must be small and testable and must never import Qt. Core has zero third-party deps, so the helper works under pkexec's reset `PATH` and system Python. | — |
| 4 | Privilege | **pkexec + one helper, one prompt** | Single authentication for a whole transaction gives atomic UX and a single place to log. | Cancellation or resumable jobs become a requirement → D-Bus daemon |
| 5 | Package manager | `PackageManager` Protocol, pacman implementation | "Arch now, portable later" without a rewrite. | A second backend actually lands |
| 6 | Profiles | **Tiered: `core` / `recommended` / `full`, cumulative** | Raw groups are either 3 GB (`kde-applications`) or incomplete (none of the Hyprland stack is grouped). | Users never pick a tier |
| 7 | Display manager | **Detect; never replace an existing one.** Keep what is active; enable one that is installed but disabled; install SDDM only when none exists and the profile is a full desktop. | `gdm` and `sddm` both own `display-manager.service`. Replacing a working login screen is the fastest way to produce an unbootable machine. Group installs can pull a DM as a side effect, so groups are expanded and foreign DM packages are removed from the transaction. | — |
| 8 | Safety net | btrfs/snapper snapshot (optional) + mandatory `pacman -Sp` dry-run | pacman is transactional per package but not per *plan*; a snapshot is the only cheap undo for "GNOME pulled 40 packages I did not want". | Root is not on btrfs → dry-run only |
| 9 | App visibility | `OnlyShowIn` on user overrides, **unprivileged** | See `app-visibility.md`. Per-session gating with zero login hooks and zero root file writes. | A target launcher ignores `OnlyShowIn` |
| 10 | App defaults | `~/.config/<desktop>-mimeapps.list` | Spec-defined, higher precedence than `mimeapps.list`, and never touches the user's own `mimeapps.list`. | — |
| 11 | State | `/var/lib/deswitch/state.json` (root: installed packages) + `~/.local/state/deswitch/` (user: overrides) | Uninstall needs the exact package list; guessing with `pacman -Rns <group>` cascades into shared deps. | — |
| 12 | Build order | `probe` before the filtering engine | `OnlyShowIn` support is launcher-specific and undocumented in places. Measure, then implement. | — |

## Layering

```
deswitch (CLI)  ──┐
                  ├──> core: detect / profiles / pkg / desktop / probe
deswitch-gui ─────┘         │
                            │ (same argv + JSON-lines)
pkexec deswitch-helper ─────┘
```

The helper receives a fully resolved plan (packages already expanded), so it
does not need to parse profiles or make policy decisions. Any decision the user
could disagree with happens before the password prompt.

## Privilege model

- Root work: `pacman`, `systemctl enable <dm>` (only if no DM exists), the
  pre-install snapshot. Nothing else.
- Everything in `~/.local/share/applications` and `~/.config` is written **as
  the user**, after the transaction, by `deswitch apps sync`.
- No `shell=True` anywhere; argv lists only.

### Event protocol (helper → caller, stdout, one JSON object per line)

```json
{"event": "plan",   "state": "accepted", "profile": "hyprland", "packages": 23}
{"event": "phase",  "name": "snapshot", "state": "start", "tool": "snapper"}
{"event": "phase",  "name": "snapshot", "state": "skipped", "reason": "unavailable"}
{"event": "phase",  "name": "state", "state": "in_progress"}
{"event": "phase",  "name": "install",  "state": "start", "total": 23}
{"event": "pkg",    "name": "dolphin",  "current": 12, "total": 418}
{"event": "replacing", "line": ":: replacing foo with bar"}
{"event": "hooks",  "state": "start"}
{"event": "log",    "line": ":: downloading..."}
{"event": "phase",  "name": "install",  "state": "ok"}
{"event": "error",  "code": "pacman_failed", "detail": "..."}
{"event": "done",   "exit": 0, "profile": "hyprland"}
```

pacman runs with `--noprogressbar`; its `\r` progress output is non-parseable and
is replaced by `pkg` events derived from the printed package list. The GUI reads
these with `QProcess` (not a thread) and maps them onto a progress state machine;
the CLI prints them.

## Pipeline

```
1 detect   no root   os-release, pacman, existing DM, sessions, launchers,
                     root fs, snapshot tool, polkit agent
2 plan     no root   profile + tier -> `pacman -Sg` group expansion -> remove
                     foreign display-manager packages -> `pacman -Sp` resolution
                     (real download size, unknown names surface here)

Group seeds are expanded before resolution because pacman's `--ignore` does not
filter group members and `--assume-installed` does not either. The trade-off is
that the profile's packages are installed explicitly; `/var/lib/deswitch/state.json`
is the source of truth for removal, not pacman's dependency markings.
3 confirm  CLI/GUI   show resolved count + size; --dry-run prints exact argv
4 apply    root      lock -> snapshot -> state(in_progress) -> pacman -S --needed
                     --noconfirm --noprogressbar -> enable DM only if none
                     -> state(complete) -> log
5 sync     user      write OnlyShowIn overrides + <desktop>-mimeapps.list
6 verify   no root   session file exists, DM enabled, overrides applied
```

Steps 5 and 6 are optional and re-runnable: a package update is repaired with
`deswitch apps sync`, without root. Step 3's no-op short circuit means an
already-installed profile never asks for a password.

## State

Two stores, deliberately separate:

| Path | Owner | Contents |
|---|---|---|
| `/var/lib/deswitch/state.json` | root, mode 0644 | installed profiles, exact package lists, status |
| `/var/log/deswitch/<utc>-<name>.log` | root, mode 0640, last 20 kept | every event plus raw tool output |
| `~/.local/state/deswitch/overrides.json` | user | app-visibility overrides and per-desktop MIME files |

```json
{
  "version": 1,
  "profiles": {
    "hyprland": {
      "tier": "core",
      "status": "complete",
      "added": ["hyprland", "hyprpolkitagent"],
      "previously_present": ["hyprland"],
      "installed_at": "2026-11-15T20:04:11Z",
      "snapshot": "84",
      "log": "/var/log/deswitch/2026-11-15T20-04-02Z-hyprland.log"
    }
  },
  "history": []
}
```

`state.json` is world-readable on purpose: the unprivileged CLI needs it for
`deswitch status` and for the no-op short circuit, and it contains only package
names.

Status semantics:

| Status | Meaning |
|---|---|
| `in_progress` | written *before* pacman runs; if you see it, the process was killed |
| `complete` | transaction finished |
| `incomplete` | pacman or the DM step failed cleanly; see the log |
| `removed` | `deswitch remove` ran; `added` is kept for history |

### Removal semantics

`deswitch remove <profile>` removes exactly `state.profiles[id].added`, minus any
package another active profile also added **or recorded as previously present**,
and never anything in its own `previously_present`. The helper re-checks those
invariants against its own copy of the state file and refuses a request that does
not match — the payload comes from an unprivileged process, so it is treated as
untrusted. pacman has no removal dry-run, so the cascade preview is the recorded
list plus the current orphan set.

### Helper invocation

```console
$ deswitch-helper apply  [--no-snapshot] [--plan FILE]   # plan JSON on stdin
$ deswitch-helper remove [--plan FILE]                   # removal JSON on stdin
```

Exit codes: `0` ok, `1` failed, `2` bad request, `3` locked, `4` snapshot failed.

## Testing

- `core` is tested with `tmp_path` and fake runners. No test may touch pacman,
  `~/.local/share`, or `/var/lib` unless it is explicitly marked `integration`.
- `tests/conftest.py` points `HOME` and every `XDG_*` directory at a temporary
  directory and blocks real subprocess and network calls by default.
- `Pacman` takes an injectable runner and an injectable `which`, so command
  construction, locale forcing and output parsing are tested without executing
  anything.
- The privileged path is tested by asserting the exact argv it would run, not by
  running it: `RecordingExecutor` replays canned pacman output, and every
  `Applier`/`Remover` test uses `tmp_path` for state, logs and the lock.
- Hostile-plan tests live in `tests/test_plan.py`: the helper validates profile,
  package, unit and snapshot fields before they reach argv or a log filename.
- `pytest -m integration` runs read-only checks against the real pacman sync
  database (every profile/tier resolves, and a full KDE plan does not pull a
  foreign display manager). These are deselected by default.
- `apps sync`/`apps undo` are tested against `tmp_path` XDG trees with a fake
  pacman owner map: every manifest rule (source changed, deleted, gained a
  directive, unmanaged target, dry run, hash mismatch) has a test, and no test
  writes into the real home.

## Roadmap

1. ✅ skeleton, `detect`, `plan`, `probe`
2. ✅ helper: snapshot, pacman, DM enablement, state, lock, `install`, `remove`, `status`
3. host verification: A1 (no-op install) and A5 (killed mid-transaction)
4. VM harness: A2–A4 (session appears, login, package baseline restored)
5. ✅ sync: `apps sync` / `apps undo` — `OnlyShowIn` overrides + `<desktop>-mimeapps.list`
6. GUI: plan view → confirm → QProcess progress → verify
7. PKGBUILD: `/usr/bin/deswitch`, root-owned helper, polkit action, `.desktop` entry
