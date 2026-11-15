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

The desktop file ID is the path relative to a data dir, minus `applications/`,
with `/` replaced by `-`. `$XDG_DATA_HOME` (`~/.local/share`) precedes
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
2. **Package ownership** — `pacman -Qo <file>`; if the owning package is in that
   profile's install manifest, the entry is tagged with that profile's token.
   Catches entries nobody enumerated.
3. **Categories heuristic** — `Categories=` containing `KDE` or `GNOME`.
   Corroboration only: not every entry carries these, and some carry both.

No match → untouched. That is the desired result for Firefox, kitty, GIMP, and
for a compositor profile which owns no entries at all (`hyprland.toml`,
`niri.toml` both have `owns = []`).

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

deswitch writes files 1 — one per profile — containing `[Default Applications]`
only, for example:

```ini
[Default Applications]
inode/directory=org.kde.dolphin.desktop
text/plain=org.kde.kate.desktop
```

and never touches `~/.config/mimeapps.list`, which belongs to the user.

Limit from the spec: desktop-specific files can only *set defaults*; they cannot
add or remove associations.

## Launcher compatibility

`OnlyShowIn` is a no-op in any launcher that does not evaluate it. Status column
is deliberately honest — see the probe below.

| Session | Surface | Status |
|---|---|---|
| Plasma | Kickoff / Kicker menu, Application Dashboard | expected: `KServiceGroup` checks `XDG_CURRENT_DESKTOP` — **unverified** |
| Plasma | KRunner (Super → type) | **unknown**, separate code path (`KApplicationTrader`) — most likely to ignore it |
| GNOME | App grid ("Show Applications") | expected: `GMenuTree` filters on `XDG_CURRENT_DESKTOP` — **unverified** |
| GNOME | Super-key search | expected: same app system as the grid — **unverified** |
| Hyprland/niri | fuzzel | works only with `filter-desktop=yes` (default `no`, verified in `man 5 fuzzel.ini`) |
| Hyprland/niri | wofi / rofi | unknown |
| Hyprland/niri | waybar custom menus | depends on the module; `wlr/workspaces`-style menus usually bypass it |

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

## Reverting

`~/.local/state/deswitch/overrides.json` records every file written, the system
file it shadows, and a hash of the shadowed original.

```
deswitch apps undo     # delete exactly those files, refresh the mimeinfo cache
```

Deleting the manifest by hand is also safe: the files are ordinary
`~/.local/share/applications/*.desktop` entries and can be removed individually.
