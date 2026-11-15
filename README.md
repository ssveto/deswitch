# deswitch

Install and switch desktop environments on Arch Linux, without rebuilding the
machine and without one user account per desktop.

```console
$ deswitch detect          # what does deswitch see here?
$ deswitch plan kde        # resolve packages, print sizes, change nothing
$ deswitch apps sync       # write OnlyShowIn overrides + MIME defaults (no root)
$ deswitch apps undo       # remove exactly what sync wrote
$ deswitch probe           # which launchers actually honour OnlyShowIn?
```

Status: `detect`, `plan`, `install`, `remove`, `status`, `probe`, `apps sync`
and `apps undo` are implemented. The GUI and packaging are stubs.

## Layout

```
src/deswitch/
  core/      pure Python, standard library only — detection, profiles, pacman
  helper/    root side (pkexec). Never imports Qt.
  gui/       PySide6 shell (stub)
  profiles/  bundled TOML profiles: kde, gnome, hyprland, niri
docs/        architecture and app-visibility notes
tests/       pytest, no root, no network
```

## Development

```console
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest                    # unit tests; no pacman, no network
.venv/bin/pytest -m integration     # opt-in, read-only checks against real pacman
.venv/bin/deswitch detect
```

No third-party runtime dependency for the core; PySide6 is only needed for the
GUI (`pip install '.[gui]'`, or the distro package).

## Read this before changing the design

- [docs/architecture.md](docs/architecture.md) — the decisions and why.
- [docs/app-visibility.md](docs/app-visibility.md) — how desktop entries are
  kept from mixing between environments, and what is still unverified.
