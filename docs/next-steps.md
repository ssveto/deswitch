# Next steps

Handoff for a fresh session. Baseline: 2026-11-15, after the harness/P0 batch
and the group-expansion/display-manager work.

## Baseline

```console
$ cd /ssd/GitHub/deswitch
$ .venv/bin/pytest -q                    # 169 unit tests, no pacman/network
$ .venv/bin/pytest -q -m integration     # 3 read-only checks against real pacman
$ .venv/bin/ruff check .                 # clean
$ .venv/bin/deswitch plan kde --tier core
```

All files are currently untracked in git (the initial commit predates this work).
Commit or stash the baseline before branching.

Current state:

- Implemented: `detect`, `plan`, `probe`, `install`, `remove`, `status`, the
  privileged helper (`apply`/`remove`), state/journal/lock, plan-time group
  expansion, display-manager policy.
- Stubbed: `apps sync` / `apps undo`, the GUI, packaging.
- Tests: `tests/conftest.py` isolates `HOME`/XDG, blocks real subprocesses and
  network by default, and gates host checks behind `integration`/`network`.

## Locked decisions

1. **App visibility:** never strip packager `OnlyShowIn`/`NotShowIn`. Write an
   override only when the source entry has neither. If the source later gains a
   directive, remove our override and report. Never emit both directives.
2. **Display manager:** keep an active DM; enable an installed-but-disabled one;
   install SDDM only when none exists and the profile is a full desktop;
   compositors stay at a TTY unless `--no-dm` is not passed and a DM is already
   installed. Never replace an active DM. Group members are expanded and foreign
   DM packages are removed before `pacman -Sp`.
3. **Tests:** unit tests by default; `integration`/`network` are opt-in.
4. **One user, multiple sessions.** No user creation in this milestone. All
   visibility/MIME writes happen as the user; only the helper touches root-owned
   paths.

## Milestone 1 — `apps sync` and per-desktop MIME (highest priority)

This is the remaining user-visible feature. The design is already in
`docs/app-visibility.md`; implement it, then fill in the probe findings.

### 1.1 Batch package ownership

Files: `src/deswitch/core/pkg/base.py`, `src/deswitch/core/pkg/arch.py`,
`tests/test_arch.py`.

- Add `owners(paths) -> Mapping[Path, str]` to the `PackageManager` Protocol.
- Implement it with one `pacman -Qo path...` call per chunk (200–500 paths).
  pacman prints owned lines on stdout and unowned errors on stderr with rc 1;
  parse stdout regardless of rc. Keep `LC_ALL=C`.
- Keep `owner(path)` as a thin wrapper over `owners([path])`.
- Tests: mixed owned/unowned, rc 1 with valid stdout, chunking, path with
  spaces, locale env, no `-Qo` call for an empty list.

### 1.2 Desktop-entry source index

New file: `src/deswitch/core/apps.py`.

- `xdg_data_dirs()`: parse `XDG_DATA_DIRS`, default
  `/usr/local/share:/usr/share`; include Flatpak export dirs only when they
  exist; never use `$XDG_DATA_HOME` as a source (that is the target).
- `build_index(data_dirs) -> dict[str, Path]`: scan `applications/**/*.desktop`,
  compute IDs with `desktop_id`, first data dir wins.
- `find_source(desktop_id, index)`.
- Tests: nested `applications/sub/foo.desktop` → `sub-foo.desktop`, duplicate
  IDs, symlinked entries, symlinked data dirs, Flatpak export path, missing dirs.

### 1.3 Ownership map

In `core/apps.py`:

- Curated `profile.apps.owns` IDs are authoritative.
- Package ownership: use `Pacman.owners()` once, then map each package to the
  installed profiles whose state entry has it in `added` **or**
  `previously_present`. Read `/var/lib/deswitch/state.json` (world-readable).
- Categories (`KDE`/`GNOME`) are corroboration only, never the sole owner.
- A desktop ID owned by multiple profiles gets the union of tokens, sorted.
- Tests: curated wins, package fallback, shared ID, unowned left alone, profile
  not in state ignored, state unreadable degrades to curated only.

### 1.4 Visibility decision

Pure function in `core/apps.py`:

```python
Visibility(action: "write" | "skip" | "conflict", tokens: tuple[str, ...], reason: str)
```

Truth table:

| Source state | Action |
|---|---|
| `Hidden=true` / `NoDisplay=true` | skip/report (already invisible) |
| no `OnlyShowIn`, no `NotShowIn`, owner exists | write `OnlyShowIn=<tokens>;` |
| `OnlyShowIn` present | skip/report; conflict if it excludes an owner |
| `NotShowIn` present | skip/report; conflict if it excludes an owner |
| both present | skip/report |
| no owner | skip |

Tests: every row, multiple owners, case-sensitive tokens, duplicate directives
(treat as packager-controlled).

### 1.5 Override writer and manifest

- Target: `$XDG_DATA_HOME/applications/<desktop_id>` (flat filename; the ID is
  already flattened).
- Copy the source bytes, add/replace `OnlyShowIn` only in `[Desktop Entry]`,
  write atomically with mode 0644.
- Manifest: `$XDG_STATE_HOME/deswitch/overrides.json`, mode 0644, atomic write.

```json
{
  "version": 1,
  "overrides": {
    "org.kde.dolphin.desktop": {
      "source": "/usr/share/applications/org.kde.dolphin.desktop",
      "source_sha256": "…",
      "target": "/home/u/.local/share/applications/org.kde.dolphin.desktop",
      "target_sha256": "…",
      "tokens": ["KDE"],
      "written_at": "2026-11-15T20:00:00Z"
    }
  }
}
```

Sync rules:

- Source missing → delete our target if its hash matches, drop manifest entry.
- Source hash changed → rewrite from the new source, updating the hash.
- Source gained `OnlyShowIn`/`NotShowIn` → delete our target, report.
- Target exists but is not in the manifest → conflict; never overwrite a user file.
- Manifest corrupt/unreadable → refuse to write, print the path.
- `--dry-run` prints planned writes/deletes/conflicts and changes nothing.
- Run `update-desktop-database` once at the end; report if the binary is missing.

Tests: first sync, idempotent second sync, source update, source deletion, source
gains `NotShowIn`, unmanaged user target, corrupt manifest, dry-run, atomic
failure leaves no partial file, symlinked target replaced not followed.

### 1.6 `apps undo`

- Delete only manifest-owned targets whose current hash matches `target_sha256`.
- If a target was edited by the user, refuse unless `--force`.
- Remove manifest entries; refresh the database once.
- Tests: clean undo, modified target refusal, `--force`, missing target already
  gone, manifest pruning.

### 1.7 Per-desktop MIME defaults

- For each installed profile with `apps.defaults`, write
  `$XDG_CONFIG_HOME/<token.lower()>-mimeapps.list`:

```ini
[Default Applications]
inode/directory=org.kde.dolphin.desktop
text/plain=org.kde.kate.desktop
```

- Only `[Default Applications]`; never `[Added Associations]`.
- Never touch `~/.config/mimeapps.list`.
- Write atomically, mode 0644.
- Manifest the file and hash. If it exists unmanaged, report a conflict instead
  of clobbering; v1 does not merge unmanaged files.
- Tests: exact content, profile without defaults produces no file, user file
  untouched, unmanaged conflict, atomic/mode, re-run idempotent.
- Document the limitation: per-desktop files can only set defaults, not remove
  global associations.

### 1.8 CLI

Files: `src/deswitch/cli.py`, `tests/test_cli.py`.

- `deswitch apps sync [--dry-run] [--json]`
- `deswitch apps undo [--force]`
- Exit codes: 0 ok, 1 conflicts/errors, 2 usage.
- Output: counts of written/removed/skipped/conflicts; conflict reasons include
  the source path.
- The command is unprivileged and never invokes pkexec.
- Tests: fake index/state/pacman, dry-run no writes, conflict exit code, JSON
  shape, `apps` with no subcommand stays usage error.

### 1.9 Acceptance

- `deswitch apps sync --dry-run` on a real Arch system lists expected overrides.
- `deswitch apps sync` writes only `$XDG_DATA_HOME/applications/*.desktop` and
  `$XDG_CONFIG_HOME/*-mimeapps.list`; no root, no `/usr` writes.
- A second run is a no-op.
- `deswitch apps undo` returns the user tree to its pre-sync state.
- Probe table in `docs/app-visibility.md` updated with actual findings.

## Milestone 2 — `detect` hardening

Files: `src/deswitch/core/detect.py`, `tests/test_detect.py`.

- Session dirs from `XDG_DATA_DIRS` plus `/usr/local/share` and `/usr/share`.
  Keep a `session_dirs()` function so tests can inject paths.
- Session files without `DesktopNames`: fall back to the filename stem and keep
  an `unidentified_sessions` list rather than silently dropping them.
- `_display_manager`: distinguish absent, broken symlink, regular file, and
  resolved unit. Add `display_manager_broken: bool = False` to `System`.
- Detect a polkit agent (`polkit-gnome-authentication-agent-1`,
  `polkit-kde-authentication-agent-1`, `hyprpolkitagent`, `lxpolkit`, autostart
  entries). Add `polkit_agent: str | None = None`.
- `current_desktop` fallback: `XDG_CURRENT_DESKTOP` → `XDG_SESSION_DESKTOP` →
  `DESKTOP_SESSION`.
- Catch `PermissionError` as well as `UnicodeDecodeError` per session file.
- Plan warning: compositor session + no polkit agent + profile does not provide
  one. Add `Plan.warnings` only if the JSON change is additive and tested.
- Tests: XDG-only session, unnamed session, broken/regular DM link, polkit
  present/absent, fallback desktop var, malformed file ignored.

## Milestone 3 — Profile data validation and state hardening

Files: `src/deswitch/core/profiles.py`, `src/deswitch/core/validation.py` (new),
`src/deswitch/helper/state.py`, tests.

- Move shared regexes out of `plan.py` into `core/validation.py` to avoid
  `profiles → plan` cycles: `PROFILE_RE`, `PACKAGE_RE`, `UNIT_NAME_RE`,
  `DESKTOP_TOKEN_RE`.
- Validate every bundled profile:
  - `id` matches `PROFILE_RE`, `name` non-empty.
  - `desktop_token` matches `DESKTOP_TOKEN_RE` (`^[A-Za-z0-9][A-Za-z0-9._-]*$`).
  - `session_files` absolute and end with `.desktop`.
  - `display_managers` entries match `^[a-z0-9][a-z0-9-]*$`.
  - `apps.owns`: ends `.desktop`, no `/`, unique.
  - `apps.defaults`: key contains `/`, value ends `.desktop`, no newline, unique.
  - Tier package names match `PACKAGE_RE`; cumulative tiers have no duplicates.
- `State.read`: validate profile keys with `PROFILE_RE`, tier in `TIERS`, every
  package in `added`/`previously_present` with `PACKAGE_RE`; keep the existing
  status check.
- Tests: malformed TOML (already), duplicate ID, invalid token, relative session
  path, bad default, bad package name, corrupt state package/tier/key. A data
  test should walk all bundled profiles.
- Acceptance: a typo fails at load/status with a clear message, not at write time
  or inside the helper.

## Milestone 4 — GUI

Files: `src/deswitch/gui/__main__.py`, new GUI modules, tests.

- Keep `core` and `helper` Qt-free; a static AST test already should assert this
  (add if missing).
- Extract a pure event parser from `cli._render`; test JSON-lines, malformed
  lines, and unknown events without Qt.
- Plan view: profile/tier, package count/size, snapshot, DM action/excluded,
  warnings.
- Confirm: checkbox for snapshot (if available), `--no-dm` equivalent, cancel.
- Apply: `QProcess` running `pkexec deswitch-helper apply`, plan on stdin, read
  stdout JSON lines incrementally; map `phase`/`pkg`/`error`/`done` to a progress
  state machine. Never call core synchronously on the UI thread.
- Remove view: candidates/shared/orphans from state, confirmation, QProcess.
- Tests: parser and state machine pure tests; optional `pytest-qt` for widgets.
- Acceptance: no freeze during a fake long-running helper; cancel/close behavior
  does not leave a root process orphaned (document if not supported yet).

## Milestone 5 — Packaging and host verification

- PKGBUILD: `/usr/bin/deswitch`, root-owned helper, polkit action for
  `pkexec deswitch-helper`, desktop entry, `python` dependency, optional PySide6.
- Verify the wheel contains `deswitch/profiles/*.toml`.
- Host checks:
  - A1: `install --dry-run` on an already-complete profile asks for no password.
  - A5: kill the helper mid-pacman; state remains `in_progress`, log exists.
  - A2–A4 in a VM: session appears, login works, removal restores the package
    baseline.
- CI: ruff + unit on every push; integration job on Arch only.

## Known traps / invariants

- `pacman --ignore` does **not** filter group members. `--assume-installed` does
  not either. Expand groups and build an explicit list.
- pacman is localized. Force `LC_ALL=C`/`LANG=C` whenever parsing output.
- `Path.read_text()` translates CRLF. Use `read_bytes().decode("utf-8")` for
  desktop entries.
- `Entry.set` collapses duplicate keys; never leave two `OnlyShowIn` lines.
- All user-file writes go through `core.fs.atomic_write_text` (temp + fsync +
  `os.replace`, mode 0644); it replaces symlinks rather than following them.
- `Plan.is_noop` must stay false when a DM still needs enabling.
- `removal_candidates` protects another profile's `added` **and**
  `previously_present`; do not remove a package another profile relies on.
- Do not write `~/.config/mimeapps.list`; only `<desktop>-mimeapps.list`.
- `apps sync` is unprivileged; the helper is only for install/remove.
- `update-desktop-database` once per sync, and never on the GUI thread.
- All tests must keep `HOME`/XDG in `tmp_path` and use `FakeRunner`/fakes;
  `integration` is the only exception and must be read-only.

## Fresh-session checklist

1. `cd /ssd/GitHub/deswitch && git status --short` — confirm nothing unexpected.
2. Commit/stash the current baseline; everything is untracked.
3. `.venv/bin/pytest -q && .venv/bin/pytest -q -m integration && .venv/bin/ruff check .`
4. Read `docs/architecture.md`, `docs/app-visibility.md`, this file, and
   `tests/conftest.py`.
5. Pick milestone 1 unless a regression surfaced. Start with `Pacman.owners()`
   and the desktop index, because both are prerequisites for the sync writer.
6. After each sub-task: run the narrow test file, then the full suite and ruff.
7. Do not run real `install`/`remove` on the host without a snapshot/VM.

## Definition of done for the next session

- `apps sync`/`apps undo` and MIME files implemented with tests.
- `detect` no longer crashes on malformed or XDG-only session data; polkit and
  broken-DM states are reported.
- Invalid profile/state data fails early with clear errors.
- Full unit suite + integration checks + ruff green.
- `docs/app-visibility.md` reflects measured probe results, not expectations.
