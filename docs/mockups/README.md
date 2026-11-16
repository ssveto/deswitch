# GUI mockups

Five static studies for a single-page deswitch window. Open `index.html` in a
browser (or `xdg-open docs/mockups/index.html`) and click through the variants.
No server, no build step, no network: every file is self-contained.

They exist to choose a look before touching `src/deswitch/gui/`. The chosen
variant will be implemented as route A: a QSS stylesheet plus widget/layout
changes in `window.py`, with the data still coming from the CLI as JSON.

## What they show

Every variant has the same content and the same structure:

1. **System header** — distro, user, host, current session, display manager,
   and whether authentication is available.
2. **Installed environments** — one row per recorded profile with package
   count, install age, drift, and a Delete button. The row for the session you
   are currently running is shown disabled; `window.py` does not enforce that
   yet.
3. **Available environments** — horizontal row of the four bundled profiles.
   Selecting one resolves its plan and reveals the review: tier chips, package
   count, download size, snapshot decision, display-manager decision, warnings,
   and Install.
4. **Footer** — version, `Sync app visibility`, `Probe launchers`, pkexec state.

Data is fake and identical across the five files: EndeavourOS, user `sveto`,
KDE Plasma session, SDDM, snapper on btrfs, KDE and GNOME installed, Hyprland
selected at the `recommended` tier. **04 Mono is the chosen look**; the app
implements it through `src/deswitch/gui/style.py`.

## Deliberate QSS limits

Route A means Qt style sheets, which are a small subset of CSS. To keep the
mockup honest, none of them use:

- `box-shadow`, `backdrop-filter`, `opacity` — unsupported;
- `transition`/`animation` — impossible in QSS;
- `letter-spacing`, `text-transform` — labels are written in their final case;
- flexbox/grid **for styling** — layout comes from `QVBoxLayout`, `QHBoxLayout`
  and `QGridLayout`; the browser versions only approximate those.

What is used maps directly:

| Mockup | QSS |
|---|---|
| `background`, `border`, `border-radius` | same property names |
| `:hover`, `:checked`, `:disabled` | pseudo-states on `QPushButton`, `QRadioButton`, `QCheckBox` |
| flat colour pairs (`#1e1e2e` / `#282839`) | `QWidget#card { background: #282839; border: 1px solid #36364f; }` |
| accent border on the selected deck | `QPushButton#deck:checked { border: 1px solid #89b4fa; background: #2f3349; }` |
| monogram squares | `QLabel#monogram { background: ...; border-radius: 8px; font-weight: 700; }` |
| header gradient in 05 | `qlineargradient(x1:0, y1:0, x2:0, y2:1, ...)` |

Panels and rows become `QFrame`/`QGroupBox` subclasses; decks are checkable
`QPushButton`s in a `QButtonGroup`; the tier chips are checkable buttons; the
review is the existing `RowPanel` replaced by a two-column `QGridLayout`.

## Caveats

- Preview screenshots in `index.html` are scaled `iframe`s; open a variant
  directly for true spacing.
- Delete and Install are inert. The removal preview → confirm → `pkexec` flow
  and the install progress panel are existing behaviour and stay unchanged.
- Variant 03 puts figures in the install banner; variants 01/02/04 keep the
  key/value review. Whichever wins, warnings must stay visible without a click.

## Choosing

Pick a number. The follow-up work is the same in all cases:

1. `src/deswitch/gui/style.py` with the palette and stylesheet;
2. restructure `window.py` from three tabs into the chosen page;
3. `deswitch detect --json` for the header (today `detect` prints text only
   and exposes no username or pretty distro name);
4. a guard that refuses to delete the running session.
