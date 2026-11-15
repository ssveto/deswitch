# deswitch

Install and switch desktop environments on Arch Linux, without rebuilding the
machine and without one user account per desktop.

```console
$ deswitch detect          # what does deswitch see here?
$ deswitch plan kde        # resolve packages, print sizes, change nothing
$ deswitch apps sync       # write OnlyShowIn overrides + MIME defaults (no root)
$ deswitch apps undo       # remove exactly what sync wrote
$ deswitch probe           # which launchers actually honour OnlyShowIn?
$ deswitch-gui             # the same operations in a PySide6 window
```

Status: `detect`, `plan`, `install`, `remove`, `status`, `probe`, `apps sync`,
`apps undo` and the GUI are implemented. Packaging is a stub.

## Layout

```
src/deswitch/
  core/      pure Python, standard library only — detection, profiles, pacman
  helper/    root side (pkexec). Never imports Qt.
  gui/       PySide6 shell around the CLI (optional `gui` extra)
  profiles/  bundled TOML profiles: kde, gnome, hyprland, niri
docs/        architecture and app-visibility notes
tests/       pytest, no root, no network; Qt tests skip without PySide6
```

## Development

```console
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'          # CLI, helper and unit tests
.venv/bin/pip install -e '.[dev,gui]'      # also run the GUI and its tests
.venv/bin/pytest                    # unit tests; no pacman, no network
.venv/bin/pytest -m integration     # opt-in, read-only checks against real pacman
.venv/bin/deswitch detect
.venv/bin/deswitch-gui
```

No third-party runtime dependency for the core; PySide6 is only needed for the
GUI (`pip install '.[gui]'`, or the distro package `pyside6`). Qt tests are
skipped when it is absent, so the default suite stays dependency-free.

### Testing in a VM

`scripts/vm/` boots a throwaway Arch cloud VM with QEMU/KVM and installs the
built wheel, so package, session and `apps sync` checks run against real
packages without touching the host:

```console
sudo pacman -S --needed qemu-full   # once
scripts/vm/vm.sh up --graphical     # also opens VNC on 127.0.0.1:5901
scripts/vm/provision.sh             # upgrade, install pip, install the wheel
scripts/vm/vm.sh ssh 'deswitch detect'
scripts/vm/vm.sh shot /tmp/vm.png   # console screenshot via the QEMU monitor
```

See [scripts/vm/README.md](scripts/vm/README.md).

## Read this before changing the design

- [docs/architecture.md](docs/architecture.md) — the decisions and why.
- [docs/app-visibility.md](docs/app-visibility.md) — how desktop entries are
  kept from mixing between environments, and what is still unverified.
