# Next steps

Handoff for a fresh session. Baseline: 2026-11-15, after milestones 1–5
(`apps sync`/`apps undo`/MIME, `detect` hardening, profile/state validation, the
GUI, and packaging + seat verification).

## Baseline

```console
$ cd /ssd/GitHub/deswitch
$ .venv/bin/pytest                       # 408 unit tests, no pacman/network
$ .venv/bin/pytest -q -m integration     # 3 read-only checks against real pacman
$ .venv/bin/ruff check .                 # clean
$ .venv/bin/deswitch plan kde --tier core
$ .venv/bin/deswitch apps sync --dry-run # 0 changes on a host with no state.json
$ QT_QPA_PLATFORM=offscreen .venv/bin/python -m deswitch.gui   # starts, resolves plans
$ scripts/package.sh                     # needs the makedepends; writes dist/
```

Eight commits establish the baseline: `daf6a84` (skeleton), `3a64303`
(pre-milestone baseline), `5947e13` (apps sync, detect hardening, validation),
`6155068` (event parser, layering tests), `f9e62b3` (VM harness), `c18ecaa` (GUI
plus the fixes from VM verification), `022006e` (packaging, CI, helper root
guard) and `123ebb3` (packaging docs). The checksum and launcher-probe commits
follow; `git log --oneline` is authoritative.

Current state:

- Implemented: `detect`, `plan`, `probe`, `install`, `remove`, `status`,
  `apps sync`, `apps undo`, the privileged helper (`apply`/`remove`),
  state/journal/lock, plan-time group expansion, display-manager policy, the
  GUI, the PKGBUILD and CI.
- Packaging: `packaging/PKGBUILD` installs the three scripts, the polkit action,
  the desktop entry, the icon and the license. `scripts/package.sh` builds from
  `HEAD`. `.github/workflows/ci.yml` runs ruff/unit, offscreen GUI tests, Arch
  integration checks and a package build/install.
- Tests: `tests/conftest.py` isolates `HOME`/XDG, blocks real subprocesses and
  network by default, and gates host checks behind `integration`/`network`.
  GUI tests are skipped unless PySide6 is importable; they may start only a
  throwaway `python -c` child through `QProcess`.
- VM harness: `scripts/vm/` boots the official Arch cloud image under QEMU/KVM,
  seeds it with cloud-init, SSHes in and exposes the QEMU monitor for keystrokes
  and screenshots. `scripts/vm/provision.sh` installs the built wheel. See
  `scripts/vm/README.md`.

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

## Landed before this session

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
- CLI: `apps sync [--dry-run] [--json]`, `apps undo [--force] [--json]`; conflicts exit 1,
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

### GUI (milestone 4)

- `core/events.py`: pure JSON-lines parser (`parse_line`, `parse_stream`) and a
  `Progress` state machine covering `plan`/`phase`/`pkg`/`log`/`replacing`/
  `error`/`done`. Malformed lines become `raw`, unknown objects become
  `unknown`, both retain the original text. `cli._render` uses it.
- `tests/test_layering.py`: AST checks that `core` and `helper` never import
  Qt, `core` never imports `helper`/`gui`, and `core` has no third-party
  runtime imports.
- `deswitch/commands.py`: one place that locates `deswitch` and
  `deswitch-helper` (packaged script on `PATH`, else the current interpreter's
  module form). Shared by the CLI and GUI.
- CLI JSON additions for the GUI, all additive:
  `status --json` (every bundled profile: installed/status/tier/drift/session),
  `remove --json` (removal preview plus shared packages and orphans) and
  `apps undo --json`.
- `gui/present.py`: Qt-free rendering of plan/status/removal/apps artifacts and
  `describe_progress`. All input is treated as untrusted JSON.
- `gui/process.py`: `CliProcess` (one JSON document at exit) and
  `HelperProcess` (incremental JSON lines into `core.events.Progress`) on
  `QProcess`. Both force `LC_ALL=C`, capture stderr, surface start failures and
  terminate-then-kill on cancel.
- `gui/window.py`: tabs for Install (profile/tier, resolved plan, snapshot
  toggle, DM decision, warnings, apply), Remove (candidates/shared/orphans,
  confirmation, helper) and App visibility (sync/undo, dry run, report).
  `closeEvent` asks before closing during a transaction.
- `gui/__main__.py` and the `deswitch-gui` console script. PySide6 stays an
  optional extra; the module exits with a package hint when it is missing.
- Tests: `test_gui_present.py` (pure), `test_gui_process.py` (real `python -c`
  children through `QProcess`) and `test_gui_window.py` (signal-emitting fakes,
  including cancel and close behavior). Qt tests skip when PySide6 is absent.
- Verified locally offscreen: the window starts, `status --json` runs, and
  resolving the default profile produced 107 packages / 191 MB. No install or
  remove was run.

**Cancel caveat:** the GUI terminates its child and kills it after five seconds,
but pkexec may not forward the signal to the elevated helper. A pacman
transaction can therefore finish under root after the window stops listening;
state and the journal still record the outcome. This is documented in
`docs/architecture.md` and in the close/cancel dialogs.

### VM verification (2026-11-15)

Harness: `scripts/vm/` — headless QEMU, official Arch cloud image, cloud-init
seed, SSH on `127.0.0.1:2222`, QEMU monitor for keystrokes and screenshots.
Guest: 2 vCPU / 3 GB RAM / 25 GB overlay, KDE core (469 packages, 521 MiB) then
GNOME core (127 new packages, 481 MiB).

- **A1:** after KDE was complete, `deswitch install kde --tier core --yes`
  printed "already installed; nothing to do", exited 0 and never invoked
  pkexec.
- **A5:** SIGKILLed the helper and pacman during the GNOME install.
  `state.json` kept `gnome: in_progress` and the journal existed. Removing the
  stale `/var/lib/pacman/db.lck` (after confirming pacman was gone) and
  re-running the same plan completed it: `status` showed `complete`, 0 drift.
  Re-running while the lock existed correctly produced `incomplete` instead.
- **A2/A3:** sddm was active, `plasma.desktop` and `gnome.desktop` were present,
  and autologin produced a Wayland seat session for each (`Desktop=KDE` with
  `kwin_wayland`/`plasmashell`; `Desktop=GNOME` with `gnome-shell`).
- **A4:** `remove gnome` removed 127 packages, `remove kde` removed 469. The
  final package set is identical to a reproduced baseline: 192 packages, empty
  `diff`.
- **apps sync:** first run wrote 8 overrides + 2 MIME files; second run wrote and
  removed nothing (150 skips); `apps undo` removed all 10 and emptied the
  manifest. Overrides differ from the source only by the added `OnlyShowIn`
  line; the global `~/.config/mimeapps.list` was never created.
- **probe table:** Plasma Kickoff, Plasma KRunner, GNOME app grid and GNOME
  Super search all honour `OnlyShowIn`. The Plasma dashboard is not enabled;
  wofi/rofi still need a compositor session.

Findings from the real host and their disposition:

1. **Permanent source conflicts — fixed.** Three entries had a packager
   `NotShowIn` that contradicted the state-derived owner
   (`kdesystemsettings.desktop`, `org.freedesktop.IBus.Setup.desktop`,
   `org.gnome.ColorProfileViewer.desktop`). A source-only contradiction is now a
   `SKIP` ("packager intent wins"); `CONFLICT` is kept for unmanaged or edited
   targets, which are actionable. Re-verified in the VM: KDE-only `apps sync`
   exits 0 with 0 conflicts and `kdesystemsettings.desktop` as a skip.
2. **Ownership was coarse — fixed.** Package ownership attributed generic
   dependencies to the profile that pulled them (`lstopo`, Qt tools). Categories
   now veto a package-owned entry when the entry declares categories and the
   owner declares none of them; an entry or profile without categories is still
   kept. Re-verified: no `lstopo`/Qt overrides, while curated `dolphin.desktop`
   is still written.
3. **A removed DM left a broken link — fixed.** `ProfileState` now records the
   enabled unit (`display_manager`, validated against the unit-name regex).
   Removal disables it before pacman when that unit's package is actually being
   removed, removes a broken `display-manager.service` only when it points at
   the recorded unit, and re-enables it if pacman refuses the transaction.
   Re-verified: `remove kde` disabled sddm and removed the link.
4. **Removed profiles reported drift — fixed.** `status` and `status --json`
   return no drift for `removed` entries; installed/`in_progress` entries still
   report real drift.
5. **Undo is manifest-exact, not tree-literal — accepted.** `apps undo` leaves
   the `update-desktop-database` caches (`intent.cache`, `mimeinfo.cache`) and
   the applications directory behind. The manifest rule is intentional; the
   acceptance wording now says "removes every deswitch-written file", not
   "restores the tree".

`pkexec` over an SSH TTY worked once `polkit` was installed: its internal text
agent authenticated the test user, and the full `deswitch install hyprland
--tier core --yes` → pkexec → helper path completed. The matching
`deswitch remove hyprland --yes` restored the pre-install package set exactly
(369 → 194 after removing the 175 recorded packages). The polkit **graphical**
agent path was verified in the later packaging session (below).

**Correction (2026-11-15):** the package's polkit action allows only the active
seat session (`allow_active=auth_admin_keep`, `allow_inactive=no`,
`allow_any=no`), so an SSH-started process is denied without a prompt. The
earlier SSH result must have used the generic `org.freedesktop.policykit.exec`
action before the package policy was installed. The CLI no longer pipes the plan
to pkexec on stdin — it writes a temporary file and passes `--plan`, and starts
`pkttyagent` for a text session — but no text agent can override an
inactive-session denial. Exercise install/remove from the seat, or use the
VM-only sudo fallback documented in `runVM.md`. Hyprland's `hyprpolkitagent` is
installed by the profile but is not started automatically; run it inside the
seat or add it as `exec-once`.

### Milestone 5: packaging, CI and the graphical polkit path

- `packaging/PKGBUILD`, `deswitch.desktop`, `deswitch.svg` and
  `org.deswitch.policy` are installed under `/usr`. The polkit action is
  `org.deswitch.helper`, uses `auth_admin_keep` and carries
  `org.freedesktop.policykit.exec.path=/usr/bin/deswitch-helper` so elevation
  cannot fall back to the generic `org.freedesktop.policykit.exec` action.
- `scripts/package.sh` archives `HEAD` (the tree must be clean), stages it with
  the static files, runs `makepkg` and copies the package into `dist/`. It
  refuses a `pkgver` that differs from `src/deswitch/__init__.py`.
- Locally the package built with `makepkg --nodeps` and temporary build tools;
  the extracted tree ran `deswitch --version`, `deswitch detect`, the no-display
  GUI hint and the helper's `not_root` refusal. Nothing was installed on the
  host.
- In the VM, the wheel that `provision.sh` had installed was uninstalled first
  (a pip copy conflicts with `pacman -U`), then the package was installed.
  `pkaction --action-id org.deswitch.helper --verbose` showed the exec.path
  annotation; `deswitch detect` and the profile set worked from `/usr/bin`.
- `deswitch-gui` now goes through `deswitch.gui.__main__`, so a missing PySide6
  prints the package hint instead of importing `window` (which imports Qt) and
  raising a traceback. The helper refuses a non-root direct invocation with a
  `not_root` JSON event and exit 2.
- Seat test: sddm autologin into Plasma Wayland, `polkit-kde-agent` running, and
  the GUI started from `~/.config/autostart` so its process belongs to the seat
  session. The Install tab resolved GNOME recommended (155 packages, 221.2 MiB,
  sddm kept); after the in-window confirmation the polkit agent showed
  "Authentication is required to change installed desktop environments".
  Typing the test password completed the transaction through pkexec and the
  helper: the GUI reached 100% / "Finished", and `deswitch status` reported
  `gnome complete recommended 155 0 yes`.
- CI (`.github/workflows/ci.yml`): ruff + unit on Python 3.11 and 3.13; an
  offscreen GUI job with PySide6; an Arch container that runs the unit suite and
  the read-only integration checks; and an Arch `base-devel` job that builds the
  package as a non-root user, installs it, runs `pkaction` and validates the
  desktop entry.
- Checksums: `scripts/package.sh` builds a deterministic archive from the
  tracked build inputs (fixed mtime/owner/gzip time), verifies `sha256sums[0]`
  and offers `--update-checksums` for source changes. All five PKGBUILD entries
  are real sums, no `SKIP` remains.
- Launcher probe: in a Hyprland session (fuzzel 1.15, wofi 1.5.3, rofi 2.1.1,
  `XDG_CURRENT_DESKTOP=Hyprland`), fuzzel shows all three probe entries by
  default and filters correctly with `--filter-desktop`; wofi `--show drun` and
  rofi `-show drun` filter by default. Recorded in `docs/app-visibility.md`.

### Not verified on the development host

- The host itself still has no KDE/GNOME packages and no state file, so all
  package/session checks above were done in the VM. A1/A5 were therefore not
  repeated against the packaged install on a physical machine.
- The Plasma application dashboard and waybar custom menus (see
  `docs/app-visibility.md`).

## Remaining work

### Milestone 4 — GUI: done

See "Landed before this session". Keep `core`/`helper` Qt-free and reuse
`core.events` in any future GUI work.

### Milestone 5 — Packaging and host verification: done

Done:

- The wheel contains all four profiles and the `deswitch`, `deswitch-gui`,
  `deswitch-helper` scripts; it installs and runs in the VM.
- A1, A5 and A2–A4 in the VM; KDE+GNOME install, `apps sync` round trip and the
  probe table (see "VM verification").
- Removal restores an identical package baseline.
- PKGBUILD plus `scripts/package.sh`; the package installs the CLI, GUI, helper,
  polkit action, desktop entry and icon, and was installed and inspected in the
  VM.
- GUI apply through the real `polkit-kde-agent` in a Plasma Wayland seat
  (GNOME recommended, 155 packages), including the full state/status result.
- Real checksums in the PKGBUILD, verified against a deterministic source
  archive by `scripts/package.sh`.
- Hyprland launcher measurements for fuzzel, wofi and rofi.
- CI covers ruff/unit, offscreen GUI tests, Arch integration and a package
  build/install.

Remaining, all release hygiene rather than code:

- Push the branch and confirm the CI jobs; the package job is the end-to-end
  PKGBUILD test. This checkout has no GitHub credentials (HTTPS has no helper,
  `git@github.com` rejects the key), so the push was not possible here.
- Re-check A1/A5 on a physical host only if the package layout differs from the
  wheel/package installs used here.
- The Plasma application dashboard and waybar custom menus remain unmeasured
  (not launchers with a stable filter path).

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
- GUI: no core operation that shells out may run on the UI thread. `plan`,
  `status`, removal preview and `apps sync/undo` go through `CliProcess`;
  apply/remove go through `HelperProcess`. `gui/present.py` must stay Qt-free so
  it is testable without a display.
- GUI cancel/close only terminates the child process. pkexec may leave the
  elevated helper running; never claim that cancel stops pacman.
- The polkit action is selected by `exec.path`. Keep the helper at exactly
  `/usr/bin/deswitch-helper`; moving it makes pkexec fall back to the generic
  `org.freedesktop.policykit.exec` action and `pkaction --action-id
  org.deswitch.helper` no longer describes what runs.
- Exercise the GUI from the graphical session itself (autostart entry, desktop
  launcher or the seat's terminal), not over SSH. `allow_active` evaluates the
  caller's session; an SSH-started process is not the active seat session.
- In the VM, `pip uninstall` a previously installed wheel before `pacman -U`.
  Unowned site-packages files make pacman refuse the transaction.
- The probe table is about launchers, not about the entries. KRunner/Kickoff
  collapse several matches that share a name prefix; search the distinguishing
  word before concluding "hidden". A session that started before `deswitch
  probe` may need a re-login (GNOME Shell, KDE ksycoca).
- The VM's guest disk is disposable; `scripts/vm/README.md` has the reset and
  screenshot commands. `/tmp` in the guest is tmpfs and does not survive a
  reboot — keep baselines under `/home/sveto` or copy them to the host.
- All tests must keep `HOME`/XDG in `tmp_path` and use `FakeRunner`/fakes;
  `integration` is the only exception and must be read-only. Qt tests may start
  a throwaway `python -c` child through `QProcess`; widget tests use fakes.

## Fresh-session checklist

1. `cd /ssd/GitHub/deswitch && git status --short` — commit any uncommitted
   milestone work before branching.
2. `.venv/bin/pytest -q && .venv/bin/pytest -q -m integration && .venv/bin/ruff check .`
3. Read `docs/architecture.md`, `docs/app-visibility.md`, this file, and
   `tests/conftest.py`.
4. Push with credentials and watch the CI jobs; otherwise the code work is
   complete. Re-run the VM checks only if a regression surfaced.
5. After each sub-task: run the narrow test file, then the full suite and ruff.
6. Do not run real `install`/`remove` on the host; use `scripts/vm/`.

## Definition of done for the next session

- ✅ GUI plan/confirm/apply/remove flow implemented with a pure, tested event
  parser and progress state machine.
- ✅ A1/A5 and A2–A4 verified in the VM; removal restores an identical package
  baseline.
- ✅ `apps sync` exercised against a real KDE + GNOME install: second run writes
  nothing, `apps undo` removes every deswitch-written file.
- ✅ Launcher probe table contains observations, not expectations, including
  fuzzel/wofi/rofi in a Hyprland session.
- ✅ Package builds and installs the CLI, GUI, helper, polkit action and desktop
  entry; real `pkexec` authentication is exercised from a seat session, and all
  PKGBUILD checksums are pinned and verified by `scripts/package.sh`.
- ✅ CI covers ruff + unit on every push, an offscreen GUI job, Arch integration
  checks and a package build/install. The workflow has not run on GitHub yet
  because this checkout has no push credentials.
- ✅ Source-level conflict and generic-tool ownership findings are decided.
- ✅ Full unit suite + integration checks + ruff green.

## GUI redesign — 04 Mono (2026-11-16)

- Five static studies live in `docs/mockups/`; **04 Mono** was chosen and is the
  spec for the shipped window. `src/deswitch/gui/style.py` is the QSS
  translation, applied in `gui/window.py:main`.
- The tab widget is gone. One page: header, installed rows, environment decks,
  review for the selected deck, footer with app visibility. Removal and app
  visibility are dialogs; `probe` stays CLI-only by design.
- Selecting a deck auto-resolves `plan --json`; a stale response (other profile
  or tier) is dropped instead of overwriting the review.
- `detect --json` now exists for the header, including pretty distro name, user,
  host, kernel and current desktop. `System` gained four presentation-only
  fields with defaults so existing constructors keep working.
- Profiles expose an optional single-line `description` (validated, ≤160 chars).
- Deleting the running session is refused in two places: the row's button is
  disabled, and `open_removal` checks `XDG_CURRENT_DESKTOP` again.
- Still QSS-limited by design: no shadows, transitions or generated content;
  the checkmark is a filled square, the chip prefix is literal text, and deck
  separators are 1px `QFrame` widgets.
- Verified: ruff, full offscreen suite, `deswitch plan kde --json`, real
  `detect --json`, and a headless start of `deswitch-gui`. The mockup screenshots
  used for comparison live in `docs/mockups/`.
- After committing, `scripts/package.sh --update-checksums` is required before a
  package build: the PKGBUILD pins a source archive checksum over `src/`.

## Multi-backend and four new profiles (2026-11-16)

- Profiles now carry one package table per backend (`[packages.arch]`,
  `[packages.apt]`); tiers are cumulative *within* a backend. A profile without
  a table for the active backend fails in `plan`, before pkexec.
- New profiles: `xfce`, `lxqt`, `cinnamon` (full desktops) and `sway`
  (compositor, `owns = []`). `kde`, `gnome` and the new four ship apt lists;
  `hyprland` and `niri` remain Arch-only.
- Backend selection lives in `core/pkg/__init__.py` (`for_system`,
  `manager_by_id`): Arch family → `Pacman`, Debian/Ubuntu → `Apt`, otherwise
  whichever binary is on `PATH`. `detect` and `detect --json` report the choice.
- Plans carry `package_manager`; `Plan.from_json` accepts only `arch`/`apt`, and
  the helper's apply/remove pick the same backend. Remove requests also carry
  the field (default `arch` for older payloads).
- apt specifics: no `groups()`; `dpkg-query -W` for installation state;
  `dpkg -S` for ownership; `apt-get --simulate` for size/unknown names;
  `apt-get purge -y` for removal (no implicit autoremove); dpkg conffile
  prompts are forced to the packaged defaults.
- Debian display manager: `gdm3` is not in the DM registry, so an active one is
  kept as unmanaged; SDDM remains the only auto-installed manager.
- Debian sway uses `lxpolkit` (there is no `polkit-gnome` in trixie) and
  `mako-notifier` instead of Arch's `mako`.
- GUI: the Available section wraps at four cards per row with 1px `vline` /
  `hline` rules.
- Verified on the Arch host: full unit suite, `ruff check`, `pytest -m
  integration` (new profiles resolve against the real pacman repos), and
  `deswitch plan xfce|lxqt|cinnamon|sway`. The apt backend was also exercised
  against a `debian:trixie-slim` container: every apt tier resolves with a real
  download size, and `dpkg-query`/`dpkg -S` parsing was checked against the
  live package database. A packaged Debian/Ubuntu VM run is still pending.
