# Packaging

One PKGBUILD, installed entirely under `/usr`:

| Path | What |
|---|---|
| `/usr/bin/deswitch` | unprivileged CLI |
| `/usr/bin/deswitch-gui` | GUI (needs the optional `pyside6`) |
| `/usr/bin/deswitch-helper` | root helper, run only through `pkexec` |
| `/usr/share/polkit-1/actions/org.deswitch.policy` | restricts the polkit action to that exact helper |
| `/usr/share/applications/deswitch.desktop` | launcher |
| `/usr/share/icons/hicolor/scalable/apps/deswitch.svg` | icon |

`deswitch-helper` is root-owned like everything else in the package; it is not
setuid. Authentication goes through the polkit action
`org.deswitch.helper`, which uses `auth_admin_keep` so a GUI apply and a
follow-up remove share one timestamp. `deswitch` and `deswitch-gui` stay
unprivileged and write only to the user's home.

## Build

```console
sudo pacman -S --needed base-devel python-build python-installer python-hatchling python-wheel
scripts/package.sh
sudo pacman -U dist/deswitch-0.1.0-1-any.pkg.tar.zst
```

`scripts/package.sh` archives `HEAD` (the tree must be clean), stages it with
the PKGBUILD and the static files, runs `makepkg`, and copies the package into
`dist/`. Arguments after the script name are passed to `makepkg`, for example
`--nodeps` when the build tools are already on `PATH`.

The `sha256sums` in the PKGBUILD are `SKIP` because the source is a local
archive. Replace them with real sums before publishing the package.

## Verify

```console
pacman -Ql deswitch | grep -E 'bin/|polkit|applications/'
pkaction --action-id org.deswitch.helper --verbose
deswitch detect
deswitch-gui
```

`pkaction` should print the action with the `exec.path` annotation pointing at
`/usr/bin/deswitch-helper`. Running the helper directly as the user exits 2 with
a `not_root` event; only `pkexec` elevates it.

## Packaging tests

The unit suite never installs the package. The VM harness
([`scripts/vm/`](../scripts/vm/README.md)) is where the built package is
installed and exercised with real `pacman`, `sddm` and a polkit agent.

Verified 2026-11-15 in the VM: `pacman -U` installed every path above,
`pkaction --action-id org.deswitch.helper --verbose` showed the exec.path
annotation, and a GNOME install from the GUI authenticated through
`polkit-kde-agent` and completed through the packaged helper.
