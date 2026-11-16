# Running deswitch in the test VM

This walks from a fresh checkout to the CLI, then to the GUI inside the
QEMU/KVM test VM. Background is in [`scripts/vm/README.md`](scripts/vm/README.md);
packaging is in [`packaging/README.md`](packaging/README.md).

Two things explain most confusion:

- The VM is a **bare Arch cloud image**. It has no desktop, no display manager
  and no application menu until you install one. Logging in as `sveto` at the
  console gives you a shell, nothing more.
- `deswitch` is a **CLI command**, `deswitch-gui` is the window. A pip/wheel
  install provides both commands but **no menu entry**. The menu entry, icon and
  polkit action come only from the pacman package.

Run everything below from the repository root: `/ssd/GitHub/deswitch`.

If you are already at the bare VM console and `deswitch` is missing or prints
nothing, jump to [Troubleshooting](#5-troubleshooting). The short version: the
base image has no deswitch, and `pacman -Q deswitch` is not the right check
because the wheel is a pip install.

## 1. Host prerequisites

```console
sudo pacman -S --needed qemu-full
ls -l /dev/kvm
```

The harness also needs `mtools` (cloud-init seed) and `curl` (base image).
`ImageMagick` is only needed for `vm.sh shot`.

## 2. Start the VM

```console
scripts/vm/vm.sh up
scripts/vm/vm.sh status
```

The first `up` downloads the Arch cloud image, creates a 25 GB overlay and waits
for SSH. Defaults:

| Item | Value |
|---|---|
| SSH | `127.0.0.1:2222`, user `sveto` |
| Password | `deswitch` (also passwordless sudo) |
| State | `~/vms/deswitch-vm/` |
| CPUs / RAM / disk | 2 / 3 GB / 25 GB |

Useful lifecycle commands:

```console
scripts/vm/vm.sh status
scripts/vm/vm.sh ssh uname -r          # one-shot command
scripts/vm/vm.sh serial                # follow the boot log
scripts/vm/vm.sh reset                 # throw the disk away and boot fresh
scripts/vm/vm.sh down                  # stop QEMU directly
```

For a clean guest shutdown, use `scripts/vm/vm.sh ssh 'sudo poweroff'` and wait
for the process to exit; `down` sends QEMU SIGTERM/SIGKILL.

`reset` wipes everything installed in the guest. Provision again after it.

## 3. CLI

Provision the VM once after `up` or `reset`:

```console
scripts/vm/provision.sh
```

This upgrades the guest, installs `python-pip`, streams
`dist/deswitch-0.1.0-py3-none-any.whl` over SSH and installs it into the system
Python. Use `scripts/vm/provision.sh --no-sync` to skip the full upgrade.

Run a command without opening a shell:

```console
scripts/vm/vm.sh ssh 'deswitch --version'
scripts/vm/vm.sh ssh 'deswitch detect'
```

Open a shell in the guest:

```console
scripts/vm/vm.sh ssh
```

Check that you are in the VM and that the CLI exists:

```console
cat /etc/hostname          # deswitch-vm
deswitch --version         # deswitch 0.1.0
deswitch detect
```

Read-only commands worth trying:

```console
deswitch plan kde --tier core
deswitch status
deswitch apps sync --dry-run
```

On a bare VM `apps sync` reports 0 changes; it has nothing to classify until a
desktop is installed.

`plan`, `status` and `apps sync` do not need root. `install` and `remove` use
`pkexec`; install polkit first if it is missing:

```console
sudo pacman -S --needed polkit desktop-file-utils
sudo systemctl start polkit-agent-helper.socket   # skipped by a boot-time install
deswitch plan kde --tier core
# in the graphical session:
deswitch install kde --tier core --yes
```

Installing `polkit` into an already-booted VM does not start
`polkit-agent-helper.socket` (it is pulled in by `sockets.target` at boot). Until
it runs, the text agent fails with "needs to be setuid root" and pkexec reports
"AUTHENTICATION FAILED" / "Not authorized". Start the socket as above or reboot;
`polkit.service` alone is not enough.

Expect about 469 packages / 521 MiB for KDE core. In the seat, `pkexec` may ask
for the `sveto` password (`deswitch`) through the polkit agent.

The packaged polkit action (`org.deswitch.helper`) allows only the **active seat
session** (`allow_active=auth_admin_keep`, `allow_inactive=no`,
`allow_any=no`). A process started over SSH is not the active seat, so polkit
denies it without a prompt. Run installs from the graphical session (section 4),
or use the VM-only fallback below.

The CLI passes the plan with `--plan FILE` and leaves stdin on the terminal, so
a text agent can prompt when the policy allows it. In a text session the CLI
starts `pkttyagent` automatically, but that cannot override an inactive-session
denial.

#### VM-only fallback over SSH

The test VM has passwordless sudo. Build the plan and run the helper directly;
this bypasses polkit and is only appropriate for the throwaway VM:

```console
deswitch plan kde --json > /tmp/kde-plan.json
sudo /usr/bin/deswitch-helper apply --plan /tmp/kde-plan.json
```

The helper prints JSON events rather than the CLI's progress display. After it
finishes, `deswitch status` shows the profile as installed.

Undo from the seat with:

```console
deswitch remove kde --yes
```

Note: with the wheel-only install, `pacman -Q deswitch` says "package not
found" even when the CLI works. The wheel is a pip install, not a pacman
package. Use `python -m pip show deswitch` to check it.

## 4. GUI

The GUI needs three things that the bare VM does not have: a desktop session, an
X/Wayland display, and PySide6.

### 4.1 Install a desktop and Qt

```console
scripts/vm/vm.sh ssh 'sudo pacman -S --needed --noconfirm sddm plasma-desktop plasma-workspace konsole pyside6 polkit-kde-agent'
```

If pacman cannot find the packages, refresh the databases first with
`scripts/vm/vm.sh ssh 'sudo pacman -Syu'`.

Enable the display manager (the cloud image already defaults to
`graphical.target`):

```console
scripts/vm/vm.sh ssh 'sudo systemctl enable sddm && sudo systemctl set-default graphical.target'
```

Optional passwordless login, handy for repeated runs:

```console
scripts/vm/vm.sh ssh 'sudo mkdir -p /etc/sddm.conf.d'
printf '%s\n' '[Autologin]' 'User=sveto' 'Session=plasma' \
  | scripts/vm/vm.sh ssh 'sudo tee /etc/sddm.conf.d/autologin.conf'
```

### 4.2 Reboot the VM with a display

`--graphical` is only applied at boot. If the VM is already running headless,
stop it first. Prefer a clean guest poweroff over closing the QEMU window:

```console
scripts/vm/vm.sh ssh 'sudo poweroff' || true
# wait until the guest has really exited
while scripts/vm/vm.sh status | grep -q '^running'; do sleep 1; done
scripts/vm/vm.sh up --graphical
scripts/vm/vm.sh status
```

This attaches a virtio GPU and VNC on `127.0.0.1:5901`.

Connect with any VNC client, for example:

```console
vncviewer 127.0.0.1:5901
# or
virt-viewer vnc://127.0.0.1:5901
```

On the host, `sudo pacman -S tigervnc` provides `vncviewer`, and
`sudo pacman -S virt-viewer` provides `virt-viewer`.

Log in as `sveto` / `deswitch`, or let autologin do it.

### 4.3 Run the GUI

Open **Konsole** in the Plasma session and run:

```console
deswitch-gui
```

If it prints `ModuleNotFoundError: No module named 'PySide6'`, install it:

```console
sudo pacman -S pyside6
```

Run the GUI **inside the graphical session**, not from an SSH shell. The polkit
agent only treats the seat session as active, so install/remove authentication
from an SSH process behaves differently. The test password is `deswitch`.

Plasma starts `polkit-kde-agent` itself. Hyprland does not start
`hyprpolkitagent` automatically; in a Hyprland seat, start it once from a
terminal in that session:

```console
/usr/lib/hyprpolkitagent/hyprpolkitagent &
```

Or add the same command as `exec-once` in `~/.config/hypr/hyprland.conf`.

### 4.4 Optional: install the packaged app (menu entry + polkit action)

The wheel does not install `/usr/share/applications/deswitch.desktop`, the icon
or `org.deswitch.policy`. To get the launcher and the packaged helper, install
the pacman package. Uninstall the pip copy first, otherwise pacman refuses the
unowned files:

```console
scripts/vm/vm.sh ssh 'cat > /tmp/deswitch.pkg.tar.zst' < dist/deswitch-0.1.0-1-any.pkg.tar.zst
scripts/vm/vm.sh ssh 'sudo python -m pip uninstall -y deswitch'
scripts/vm/vm.sh ssh 'sudo pacman -U --noconfirm /tmp/deswitch.pkg.tar.zst'
```

Verify the installed paths and the polkit action:

```console
scripts/vm/vm.sh ssh 'pacman -Ql deswitch | grep -E "bin/|polkit|applications/"'
scripts/vm/vm.sh ssh 'pkaction --action-id org.deswitch.helper --verbose'
```

The app then appears in the Plasma application menu, and `deswitch-gui` also
works from Konsole. `pyside6` stays an optional dependency of the package, so
install it separately (step 4.3).

## 5. Troubleshooting

### `deswitch: command not found`

The guest is not provisioned, or it was reset. Run:

```console
scripts/vm/provision.sh --no-sync
```

`pacman -Q deswitch` still says "not found" after that; this is a pip install.

On the host, `deswitch` is not on `PATH` either. Use `.venv/bin/deswitch`, or
run it in the guest with `scripts/vm/vm.sh ssh 'deswitch ...'`.

### `deswitch --version` prints nothing and exits 0

The command exists but the file is empty. Check:

```console
scripts/vm/vm.sh ssh 'ls -l /usr/bin/deswitch*'
```

A size of `0` means the script contents were lost, typically after the VM was
stopped hard while QEMU still had writes in its cache. Reinstall:

```console
scripts/vm/vm.sh ssh 'cat > /tmp/deswitch.whl' < dist/deswitch-0.1.0-py3-none-any.whl
scripts/vm/vm.sh ssh 'sudo python -m pip install --break-system-packages --force-reinstall /tmp/deswitch.whl'
scripts/vm/vm.sh ssh 'deswitch --version'
```

`scripts/vm/provision.sh --no-sync` does the same thing. To avoid the problem,
shut the guest down cleanly (`sudo poweroff`) instead of closing the QEMU window
or killing it.

### `Error executing command as another user: Not authorized`

With the packaged policy this is expected over SSH. The action allows only the
active seat session, and an SSH process is remote/inactive, so polkit denies it
without prompting. Check the journal:

```console
scripts/vm/vm.sh ssh 'sudo journalctl _COMM=pkexec --since "10 min ago" --no-pager'
```

Run the install from the graphical session instead (section 4), or use the
VM-only sudo fallback in section 3. `pkttyagent` only helps when the policy
allows inactive sessions; it cannot override `allow_inactive=no`.

In a graphical session, make sure the seat agent is running:
`polkit-kde-agent` for Plasma, `hyprpolkitagent` for Hyprland.

### `deswitch-gui` fails with `No module named 'PySide6'`

```console
sudo pacman -S pyside6
```

An older wheel may point `deswitch-gui` at `deswitch.gui.window:main`, so this
case shows a traceback instead of the friendly hint. The current build has the
corrected entry point. Rebuild the wheel if you want the hint without a GUI:

```console
.venv/bin/python -m build --wheel --outdir dist
```

### `deswitch-gui` cannot connect to a display

You are on a text console or an SSH shell. Start the VM with `--graphical`,
connect over VNC, and launch the GUI from Konsole in the Plasma session.

### VNC refuses the connection

The VM was started without `--graphical`. `up --graphical` does not add VNC to
an already-running VM:

```console
scripts/vm/vm.sh ssh 'sudo poweroff' || true
while scripts/vm/vm.sh status | grep -q '^running'; do sleep 1; done
scripts/vm/vm.sh up --graphical
```

### No deswitch icon in the application menu

Expected with a pip/wheel install. Install the pacman package (step 4.4), and
make sure a desktop environment is installed.

### `hostname: command not found`

The cloud image is minimal. Use `cat /etc/hostname`; it should print
`deswitch-vm`.
