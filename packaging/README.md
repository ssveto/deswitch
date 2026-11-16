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
follow-up remove share one timestamp.

The action is scoped to the active seat: `allow_active=auth_admin_keep`,
`allow_inactive=no`, `allow_any=no`. Run installs from the graphical session; an
SSH or otherwise inactive session is denied without a prompt. `deswitch` and
`deswitch-gui` stay unprivileged and write only to the user's home.

## Build

```console
sudo pacman -S --needed base-devel python-build python-installer python-hatchling python-wheel
scripts/package.sh
sudo pacman -U dist/deswitch-0.1.0-1-any.pkg.tar.zst
```

`scripts/package.sh` builds a deterministic source archive from the tracked
build inputs (`pyproject.toml`, `README.md`, `LICENSE`, `src/`) with fixed
mtimes, owners and gzip timestamp. That archive's checksum depends only on those
files, so the PKGBUILD can pin a real `sha256` while packaging and docs still
change between releases. The script verifies `sha256sums[0]` before calling
`makepkg`; after a source change, run:

```console
scripts/package.sh --update-checksums   # rewrites packaging/PKGBUILD
git commit packaging/PKGBUILD
scripts/package.sh
```

The tree must be clean, because the package is built from `HEAD`. Arguments
after the script name are passed to `makepkg`, for example `--nodeps` when the
build tools are already on `PATH`.

The source archive is generated into the staging directory, so a release that
is published outside this checkout must ship `deswitch-0.1.0.tar.gz` next to the
PKGBUILD. The static files are checksummed the same way; `--update-checksums`
covers all five entries.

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
