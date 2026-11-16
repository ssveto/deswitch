# App visibility across desktop environments

*How deswitch stops Dolphin and Nautilus from both showing up in the same
launcher, and the same for image viewers, terminals and text editors.*

## The problem

Packages are system-wide. Install Plasma and GNOME, and `/usr/share/applications`
now contains two file managers, two image viewers, two text editors. Every
launcher in every session sees all of them, for two reasons:

1. Menu visibility is not per-session by default.
2. Default MIME handlers are stored once, in `~/.config/mimeapps.list`.

Two mechanisms are needed, one for each. Both are spec-defined and both are
**unprivileged**: they write files in the user's home, never in `/usr`.

## Mechanism 1 — menu visibility via `OnlyShowIn`

`OnlyShowIn` / `NotShowIn` are evaluated against `$XDG_CURRENT_DESKTOP` when the
launcher builds its menu, not when the file is installed. A single pass therefore
serves every session forever:

```
Dolphin  -> OnlyShowIn=KDE;      visible in Plasma, hidden in GNOME/Hyprland/niri
Nautilus -> OnlyShowIn=GNOME;    visible in GNOME, hidden everywhere else
Firefox  -> (untouched)          visible everywhere
```

No login hook, no per-session files, no re-run after login.

### How the override is written

Implemented in `deswitch apps sync` (`core/apps.py`, `core/overrides.py`). The
desktop file ID is the path relative to a data dir, minus `applications/`, with
`/` replaced by `-`. `$XDG_DATA_HOME` (`~/.local/share`) precedes
`$XDG_DATA_DIRS`, and the desktop entry spec says: *"If multiple files have the
same desktop file ID, the first one in the `$XDG_DATA_DIRS` precedence order is
used."* There is **no merging** — the user copy replaces the system copy
wholesale.

So the operation is:

```
read  /usr/share/applications/org.kde.dolphin.desktop
edit  OnlyShowIn=KDE;                     (every other line preserved byte-for-byte)
write ~/.local/share/applications/org.kde.dolphin.desktop   (mode 0644, owned by the user)
run   update-desktop-database ~/.local/share/applications
```

Consequences to keep in mind:

- **Shadowing.** Package updates to that entry are invisible until
  `deswitch apps sync` runs again. This is why the manifest exists and why
  `apps sync --dry-run` is worth running after a big update.
- **`Hidden`/`NoDisplay` are preserved.** They are global, not per-session, so
  deswitch never adds them on its own.
- **Packager intent wins.** If an entry already carries `NotShowIn` or its own
  `OnlyShowIn`, it is left alone and reported. deswitch writes an override only
  when the source has neither directive, so it never has to strip packager intent
  and never emits both directives in one file. If a source later gains a
  directive, the next `apps sync` removes our override instead of keeping a stale
  copy that shadows the packager's change.

### Deciding which DE owns an entry

In priority order:

1. **Profile `apps.owns`** — the curated headline apps per profile.
2. **Package ownership** — the backend's owner query (`pacman -Qo <file>` on
   Arch, `dpkg -S <file>` on Debian), batched through `PackageManager.owners()`;
   if the owning package is in that profile's state entry
   (`added` or `previously_present`), the entry is tagged with that profile's
   token. Catches entries nobody enumerated. Profiles absent from
   `/var/lib/deswitch/state.json` never own anything.
3. **Categories** — `Categories=` containing `KDE` or `GNOME`. For a
   package-owned entry they **veto** ownership when the entry declares categories
   and no owner profile declares any of them (a desktop pulled a generic tool as
   a dependency). They can also widen an established ownership, but never create
   one. An entry or profile with no categories has no evidence either way and is
   kept.

The veto exists because package ownership is transitive: KDE's package list
includes hwloc and Qt utilities, so `lstopo` and `Qt Assistant` would otherwise
be tagged KDE-only. With the veto they are left untouched; curated `apps.owns`
entries are never vetoed.

If the root state is unreadable, ownership degrades to the curated rules for
every bundled profile and package ownership is skipped. `apps sync` says so on
stderr; it does not guess.

No match → untouched. That is the desired result for Firefox, kitty, GIMP, and
for a compositor profile which owns no entries at all (`hyprland.toml`,
`niri.toml` both have `owns = []`).

Real-host caveat (measured 2026-11-15, fixed afterwards): package ownership also
catches generic dependencies, so KDE's state pulled in `lstopo` (hwloc) and
several Qt utilities (`assistant`, `designer`, `linguist`, `qdbusviewer`,
`qv4l2`, `qvidcap`). The Categories veto now leaves those untouched while still
writing curated KDE apps such as `org.kde.dolphin.desktop`.

Also measured: three entries carry a packager `NotShowIn` that contradicts the
owner derived from state (`kdesystemsettings.desktop`,
`org.freedesktop.IBus.Setup.desktop`, `org.gnome.ColorProfileViewer.desktop`).
That is now reported as a skip, not a conflict: packager intent wins, nothing is
written, and `apps sync` exits 0. Conflicts remain for unmanaged or edited
targets, where the user can act.

A packager directive always wins. deswitch writes an override only when the
source has neither `OnlyShowIn` nor `NotShowIn`; an existing directive is
reported (and a directive that excludes the owner is a conflict). Duplicate
directives are treated as packager-controlled and skipped.

Note that hiding is *menu-only*: `OnlyShowIn` does not remove a MIME handler.
That is mechanism 2's job.

## Mechanism 2 — per-session default applications

The mime-apps spec defines a lookup order whose highest-priority entries are
`$XDG_CONFIG_HOME/$desktop-mimeapps.list`, where `$desktop` is a lowercased
component of `$XDG_CURRENT_DESKTOP`:

| precedence | file |
|---|---|
| 1 | `~/.config/kde-mimeapps.list` |
| 2 | `~/.config/mimeapps.list` |
| 3 | `/etc/xdg/...` |

deswitch writes files 1 — one per installed profile with `apps.defaults`,
containing `[Default Applications]` only, for example:

```ini
[Default Applications]
inode/directory=org.kde.dolphin.desktop
text/plain=org.kde.kate.desktop
```

and never touches `~/.config/mimeapps.list`, which belongs to the user.

Limit from the spec: desktop-specific files can only *set defaults*; they cannot
add or remove associations. A file that already exists and is not in the
deswitch manifest is reported as a conflict and left alone; v1 does not merge
unmanaged files.

## Launcher compatibility

`OnlyShowIn` is a no-op in any launcher that does not evaluate it. Status column
is deliberately honest — see the probe below.

| Session | Surface | Status |
|---|---|---|
| Plasma | Kickoff / Kicker menu | **honours `OnlyShowIn`** — measured 2026-11-15 in a VM: KDE-only visible, GNOME-only absent, always entry present when searched by its unique word |
| Plasma | KRunner (Super → type) | **honours `OnlyShowIn`** — measured 2026-11-15: same result as Kickoff, via a separate code path |
| Plasma | Application Dashboard | **not measured** — not enabled in the default Plasma session |
| GNOME | App grid ("Show Applications") | **honours `OnlyShowIn`** — measured 2026-11-15: always + GNOME-only shown, KDE-only hidden |
| GNOME | Super-key search | **honours `OnlyShowIn`** — measured 2026-11-15: always + GNOME-only shown, KDE-only hidden |
| Hyprland/niri | fuzzel | **honours `OnlyShowIn` only with filtering enabled** — measured 2026-11-15 in a Hyprland session: default shows all three probe entries; `--filter-desktop` (or `filter-desktop=yes`) shows only the always entry |
| Hyprland/niri | wofi (`--show drun`) | **honours `OnlyShowIn`** — measured 2026-11-15: always entry shown, KDE/GNOME-only entries hidden |
| Hyprland/niri | rofi (`-show drun`) | **honours `OnlyShowIn`** — measured 2026-11-15: always entry shown, KDE/GNOME-only entries hidden |
| Hyprland/niri | waybar custom menus | depends on the module; `wlr/workspaces`-style menus usually bypass it |

Measured with `deswitch probe` on an Arch cloud VM (KDE core 469 packages, then
GNOME core 127 new packages), screenshots taken from the QEMU console. The
Hyprland rows were measured in a separate Hyprland session with fuzzel 1.15,
wofi 1.5.3 and rofi 2.1.1 (native Wayland), launched with
`XDG_CURRENT_DESKTOP=Hyprland`. The cross-check was GIO's own `should_show()`
with `XDG_CURRENT_DESKTOP=KDE` and `XDG_CURRENT_DESKTOP=GNOME`: it reported
exactly the expected three-way truth table, which confirms the mechanism
independently of the UI.

Two measurement traps found on the real host:

- KRunner and Kickoff showed only **one** of the three probe entries when the
  query (`deswitch`, `probe`) matched all of them; the other entries were not
  filtered, they were collapsed in the result list. Searching the distinguishing
  word (`everywhere`, `gnome`) revealed the correct entry and showed that the
  GNOME-only entry really is hidden in Plasma. Do not conclude "hidden" from a
  shared-prefix query alone.
- The entries were created after the session started. GNOME Shell needed a
  re-login before its search cache saw them; KDE's `ksycoca` picked them up after
  `kbuildsycoca6`/re-login. This is a probe-timing artifact, not a visibility
  result.

The 2026-11-15 development host has neither Plasma nor a GNOME session; these
measurements come from the test VM. The Hyprland launchers are measured now;
waybar custom menus and the Plasma application dashboard remain unmeasured. Do
not promote an expectation to a measurement.

Nested sessions: Hyprland does not overwrite an already-set
`XDG_CURRENT_DESKTOP`, so launching Hyprland from inside Plasma keeps `KDE` and
filters the wrong way. Documented, not fixed.

## The probe

Compatibility is measured, not assumed:

```console
$ deswitch probe
wrote 3 probe entries:
  ~/.local/share/applications/deswitch-probe-always.desktop   (no OnlyShowIn)
  ~/.local/share/applications/deswitch-probe-kde.desktop      (OnlyShowIn=KDE;)
  ~/.local/share/applications/deswitch-probe-gnome.desktop    (OnlyShowIn=GNOME;)

$ deswitch probe --clean
```

Expected result: `always` everywhere; `kde` only in Plasma; `gnome` only in
GNOME. Fill the table above from the answers and re-run the probe after a Plasma
or GNOME major release — this behaviour does change between versions.

## Fallbacks when a surface ignores the filter

In order of preference:

1. **Launcher flag** — e.g. `filter-desktop=yes` in `~/.config/fuzzel/fuzzel.ini`.
   deswitch backs up the file before editing and reports the diff.
2. **DE-native hide** — Plasma's Kickoff has a "Hide Application" action. If its
   storage is stable, prefer it for the Plasma session: no file shadowing and no
   staleness. To be probed.
3. **Accept and document** — a foreign app appearing in KRunner is cosmetic; the
   app still launches. This is the agreed policy.
4. **Global `NoDisplay=true`** — hides an app from *every* session, including the
   one that owns it. Opt-in per app, never a default.

## Sync rules

`deswitch apps sync` is unprivileged and never invokes `pkexec`. It is safe to
re-run after a package update:

| Situation | Action |
|---|---|
| no manifest entry, no target | write the override, record both hashes |
| unchanged source and target | nothing (second run is a no-op) |
| source changed | rewrite from the new source |
| source disappeared | delete our target if its hash matches; drop the record |
| source gained `OnlyShowIn`/`NotShowIn` | delete our stale override; report |
| target exists but is not in the manifest | conflict; never overwrite a user file |
| managed target was edited by hand | conflict; `apps undo --force` is the way out |
| `--dry-run` | print the same plan, write nothing |

At the end it runs `update-desktop-database` once for the applications dir and
reports if the binary is missing.

## Manifest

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
  },
  "mimeapps": {
    "kde-mimeapps.list": {
      "path": "/home/u/.config/kde-mimeapps.list",
      "sha256": "…",
      "profile": "kde",
      "written_at": "2026-11-15T20:00:00Z"
    }
  }
}
```

`mimeapps` is additive; the `overrides` section is exactly what older versions
wrote. A corrupt or unreadable manifest is refused with its path, never replaced.

## Reverting

`~/.local/state/deswitch/overrides.json` records every file written, the system
file it shadows, and a hash of the shadowed original.

```
deswitch apps undo           # delete exactly those files, refresh the mimeinfo cache
deswitch apps undo --force   # also delete files edited since deswitch wrote them
```

Deleting the manifest by hand is also safe: the files are ordinary
`~/.local/share/applications/*.desktop` entries and `~/.config/*-mimeapps.list`
files and can be removed individually. `apps undo` only deletes files whose
recorded hash still matches, so a user-edited override is never lost silently.
