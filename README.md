# deswitch

Install and switch desktop environments on Arch Linux and Debian/Ubuntu,
without rebuilding the machine and without one user account per desktop.

```console
$ deswitch detect          # what does deswitch see here?
$ deswitch plan kde        # resolve packages, print sizes, change nothing
$ deswitch apps sync       # write OnlyShowIn overrides + MIME defaults (no root)
$ deswitch apps undo       # remove exactly what sync wrote
$ deswitch probe           # which launchers actually honour OnlyShowIn?
$ deswitch-gui             # the same operations in a PySide6 window
```

Status: `detect`, `plan`, `install`, `remove`, `status`, `probe`, `apps sync`,
`apps undo`, the GUI and packaging are implemented.

## Package managers and distro support

The backend is chosen from `/etc/os-release`: Arch family → `pacman`, Debian
and Ubuntu → `apt`, otherwise whichever of the two is actually on `PATH`.
`deswitch detect` prints the choice. The backend id travels in the plan, so the
root helper runs the same package manager the dry-run resolved against.

Profiles carry one table per backend, because package names differ:

```toml
[packages.arch]
core = ["xfce4-session", "xfwm4", "thunar"]

[packages.apt]
core = ["xfce4", "xfce4-session", "xfwm4", "thunar"]
```

A profile without a table for the active backend fails in `plan`, before root
is asked for. `kde`, `gnome`, `xfce`, `lxqt`, `cinnamon` and `sway` ship apt
lists; `hyprland` and `niri` are Arch-only for now. The apt names are seeds:
`plan` resolves them against the real indexes, so a name that moved between
Debian releases fails in the dry-run.

The apt backend is new: DM detection is shared, but Debian's `gdm3` is left
unmanaged (an active one is kept as-is), and removal purges the recorded
packages without an implicit `autoremove`.

## Layout

```
src/deswitch/
  core/      pure Python, standard library only — detection, profiles, package managers
  helper/    root side (pkexec). Never imports Qt.
  gui/       PySide6 shell around the CLI (optional `gui` extra)
  profiles/  bundled TOML profiles: kde, gnome, xfce, lxqt, cinnamon, sway,
             hyprland, niri
packaging/   PKGBUILD, polkit action, desktop entry and icon
scripts/     VM harness and the package build helper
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

### Building the package

The PKGBUILD is Arch-only; on Debian/Ubuntu run deswitch from a checkout with
`pip install -e '.[dev]'` (a Debian package is not built yet).
[`packaging/README.md`](packaging/README.md) has the Arch details; in short:

```console
sudo pacman -S --needed base-devel python-build python-installer python-hatchling python-wheel
scripts/package.sh                       # builds from HEAD into dist/
sudo pacman -U dist/deswitch-0.1.0-1-any.pkg.tar.zst
```

The package installs the CLI, the GUI, the root helper, a polkit action scoped
to `/usr/bin/deswitch-helper`, a desktop entry and an icon. `pyside6` stays an
optional dependency.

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
