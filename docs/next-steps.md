# Next steps

Handoff for a fresh session. Baseline: 2026-11-15, after milestone 1
(`apps sync`/`apps undo`/MIME), milestone 2 (`detect` hardening) and milestone 3
(profile/state validation).

## Baseline

```console
$ cd /ssd/GitHub/deswitch
$ .venv/bin/pytest -q                    # 348 unit tests, no pacman/network
$ .venv/bin/pytest -q -m integration     # 3 read-only checks against real pacman
$ .venv/bin/ruff check .                 # clean
$ .venv/bin/deswitch plan kde --tier core
$ .venv/bin/deswitch apps sync --dry-run # 0 changes on a host with no state.json
```

Two commits exist: `daf6a84` (skeleton) and `3a64303` (pre-milestone baseline).
The milestone 1–3 work is uncommitted at the time of writing — commit it before
branching.

Current state:

- Implemented: `detect`, `plan`, `probe`, `install`, `remove`, `status`,
  `apps sync`, `apps undo`, the privileged helper (`apply`/`remove`),
  state/journal/lock, plan-time group expansion, display-manager policy.
- Stubbed: the GUI, packaging.
- Tests: `tests/conftest.py` isolates `HOME`/XDG, blocks real subprocesses and
  network by default, and gates host checks behind `integration`/`network`.

## Locked decisions

1. **App visibility:** never strip packager `OnlyShowIn`/`NotShowIn`. Write an
   override only when the source entry has neither. If the source later gains a
   directive, remove our override and report. Never emit both directives.
2. **Display manager:** keep an active DM; enable an installed-but-disabled one;
   install SDDM only when none exists and the profile is a full desktop;
   compositors stay at a TTY unless a DM is already installed. Never replace an
   active DM. Group members are expanded and foreign DM packages are removed
   before `pacman -Sp`.
3. **Tests:** unit tests by default; `integration`/`network` are opt-in.
4. **One user, multiple sessions.** No user creation in this milestone. All
   visibility/MIME writes happen as the user; only the helper touches root-owned
   paths.
5. **Manifest is the only authority for deletion.** `apps undo` deletes a file
   only if the recorded hash still matches; `--force` is the explicit override.

## Landed in this session

### App visibility (`core/apps.py`, `core/overrides.py`, `cli.py`)

- `Pacman.owners(paths)` batches `pacman -Qo` in chunks of 256, parses stdout
  regardless of exit code, normalises keys to absolute lexical paths.
  `owner()` is a one-path wrapper.
- `xdg_data_dirs()` reads `XDG_DATA_DIRS` (default `/usr/local/share:/usr/share`),
  ignores relative entries, never includes `XDG_DATA_HOME` itself, and appends
  existing Flatpak export dirs.
- `build_index()` flattens nested IDs, first data dir wins, keeps symlinked
  entries, skips broken links.
- `ownership_map()`: curated `owns` wins; package ownership from state
  (`added` + `previously_present`) otherwise; Categories only corroborate;
  `installed=None` (unreadable state) degrades to curated rules; multiple owners
  produce a sorted token union.
- `decide_visibility()` implements the truth table, including duplicate and
  localised directives.
- `sync_overrides()`/`sync_mime()` write atomically, keep a hashed manifest,
  refuse unmanaged or edited targets, handle source update/delete/directive
  gain, prune stale records, run `update-desktop-database` once, and support
  `--dry-run`.
- `undo()` removes only manifest-owned files with matching hashes, guards against
  path traversal and never touches the global `~/.config/mimeapps.list`.
- CLI: `apps sync [--dry-run] [--json]`, `apps undo [--force]`; conflicts exit 1,
  `apps` with no subcommand is a usage error, no pkexec.

### Detect hardening (`core/detect.py`)

- `session_dirs()` merges `XDG_DATA_DIRS` with the fixed prefixes; sessions
  without `DesktopNames` fall back to the filename stem and are listed in
  `System.unidentified_sessions`.
- `_display_manager()` returns `(name, broken)` and distinguishes absent, broken
  symlink, regular unit (`ExecStart=`) and resolved unit.
- `polkit_agent` detection checks PATH, `/usr/lib`, `/usr/libexec` and autostart
  entries.
- `current_desktop` falls back through `XDG_SESSION_DESKTOP` and
  `DESKTOP_SESSION`; `PermissionError` is handled like any unreadable file.
- `Plan.warnings` is additive JSON: compositor profile with no detected and no
  profile-provided polkit agent; broken `display-manager.service`.

### Validation (`core/validation.py`)

- Shared regexes moved out of `plan.py` (`plan` and `helper/remove` import them
  from `validation`).
- `profiles.parse` validates ID, token, session paths, DM names, `apps.owns`,
  `apps.defaults`, package names and cumulative-tier duplicates.
- `State.read` validates profile keys, tiers and package names, naming the file
  and profile in the error; `ProfileState` also validates on direct
  construction.

### GUI foundation (started)

- `core/events.py`: pure JSON-lines parser (`parse_line`, `parse_stream`) and a
  `Progress` state machine covering `plan`/`phase`/`pkg`/`log`/`replacing`/
  `error`/`done`. Malformed lines become `raw`, unknown objects become
  `unknown`, both retain the original text. `cli._render` now uses it.
- `tests/test_layering.py`: AST checks that `core` and `helper` never import
  Qt, `core` never imports `helper`/`gui`, and `core` has no third-party
  runtime imports.
- GUI widgets and `QProcess` wiring are still a stub.

### Not verified on the development host

- `apps sync` against real KDE/GNOME packages. This host has no
  `/var/lib/deswitch/state.json` and no Plasma/GNOME packages, so the dry-run is
  an empty no-op. A read-only ownership probe indexed 62 entries and found no
  KDE/GNOME owner, as expected.
- Launcher rows in `docs/app-visibility.md` are marked **not measured**, not
  "expected". They need a real Plasma/GNOME login plus `deswitch probe`.

## Remaining work

### Milestone 4 — GUI

Files: `src/deswitch/gui/__main__.py`, new GUI modules, tests.

- Keep `core` and `helper` Qt-free; `tests/test_layering.py` enforces it.
- ✅ Pure event parser and progress state machine live in `core/events.py` and
  are covered by `tests/test_events.py`. Reuse them; do not duplicate the
  interpretation in Qt code.
- Plan view: profile/tier, package count/size, snapshot, DM action/excluded,
  warnings, and an `apps sync` entry point.
- Confirm: snapshot checkbox (if available), `--no-dm` equivalent, cancel.
- Apply: `QProcess` running `pkexec deswitch-helper apply`, plan on stdin, read
  stdout JSON lines incrementally; map `phase`/`pkg`/`error`/`done` to a
  progress state machine. Never call core synchronously on the UI thread.
- Remove view: candidates/shared/orphans from state, confirmation, QProcess.
- Tests: parser and state machine pure tests; optional `pytest-qt` for widgets.
- Acceptance: no freeze during a fake long-running helper; cancel/close behavior
  does not leave a root process orphaned (document if not supported yet).

### Milestone 5 — Packaging and host verification

- PKGBUILD: `/usr/bin/deswitch`, root-owned helper, polkit action for
  `pkexec deswitch-helper`, desktop entry, `python` dependency, optional PySide6.
- Verify the wheel contains `deswitch/profiles/*.toml`.
- Host checks:
  - A1: `install --dry-run` on an already-complete profile asks for no password.
  - A5: kill the helper mid-pacman; state remains `in_progress`, log exists.
  - A2–A4 in a VM: session appears, login works, removal restores the package
    baseline.
- After installing KDE/GNOME in a VM, run `deswitch apps sync --dry-run`, then
  `sync`, then verify a second run is a no-op and `apps undo` restores the tree.
- Measure the probe table from inside Plasma and GNOME; replace every
  **not measured** cell with an observation.
- CI: ruff + unit on every push; integration job on Arch only.

## Known traps / invariants

- `pacman --ignore` does **not** filter group members. `--assume-installed` does
  not either. Expand groups and build an explicit list.
- pacman is localized. Force `LC_ALL=C`/`LANG=C` whenever parsing output.
- `pacman -Qo` exits 1 when *some* paths are unowned; that is normal. Parse
  stdout, never treat the exit code as failure.
- `Path.read_text()` translates CRLF. Use `read_bytes().decode("utf-8")` for
  desktop entries.
- `Entry.set` collapses duplicate keys; never leave two `OnlyShowIn` lines.
  Duplicate packager directives are a skip, not something to normalise.
- All user-file writes go through `core.fs.atomic_write_text` (temp + fsync +
  `os.replace`, mode 0644); it replaces symlinks rather than following them.
- A managed target whose hash changed is a conflict. Never silently rewrite a
  user-edited override; `apps undo --force` is the escape hatch.
- `Plan.is_noop` must stay false when a DM still needs enabling.
- `Plan.warnings` is additive JSON; older plans without it load as `()`.
- `removal_candidates` protects another profile's `added` **and**
  `previously_present`; do not remove a package another profile relies on.
- Do not write `~/.config/mimeapps.list`; only `<desktop>-mimeapps.list`.
  `undo` refuses a manifest record for the global file.
- `apps sync` is unprivileged; the helper is only for install/remove.
- `update-desktop-database` once per sync/undo, and never on the GUI thread.
- A corrupt manifest is refused with its path; never "repair" it by overwriting.
- Invalid profile/state data must fail at load/status, never at write time or
  inside the root helper.
- All tests must keep `HOME`/XDG in `tmp_path` and use `FakeRunner`/fakes;
  `integration` is the only exception and must be read-only.

## Fresh-session checklist

1. `cd /ssd/GitHub/deswitch && git status --short` — commit any uncommitted
   milestone work before branching.
2. `.venv/bin/pytest -q && .venv/bin/pytest -q -m integration && .venv/bin/ruff check .`
3. Read `docs/architecture.md`, `docs/app-visibility.md`, this file, and
   `tests/conftest.py`.
4. Pick milestone 4 (GUI) unless a regression surfaced.
5. After each sub-task: run the narrow test file, then the full suite and ruff.
6. Do not run real `install`/`remove` on the host without a snapshot/VM.

## Definition of done for the next session

- GUI plan/confirm/apply/remove flow implemented with a pure, tested event parser
  and progress state machine.
- Package builds and installs the CLI, helper, polkit action and desktop entry.
- A2–A4 verified in a VM; A1/A5 re-checked on a real host.
- `apps sync` exercised against a real KDE + GNOME install: second run no-op,
  `apps undo` restores the tree.
- Launcher probe table contains observations, not expectations.
- Full unit suite + integration checks + ruff green.
