# Test VM

A throwaway Arch VM for milestone 5 checks: real `pacman`, real KDE/GNOME
packages, sessions, display-manager policy and `apps sync`.

It boots the official Arch cloud image with cloud-init over the serial console,
uses QEMU user-mode networking and is driven over SSH. No libvirt, no system
service, no root on the host beyond installing QEMU.

## Prerequisites

```console
sudo pacman -S --needed qemu-full
```

`mtools` (for the cloud-init seed) and `curl` are already present on this host.
The VM uses `/dev/kvm`; check with `ls -l /dev/kvm`.

## Usage

```console
scripts/vm/vm.sh up              # create the overlay + seed, boot, wait for ssh
scripts/vm/vm.sh ssh uname -r    # run a command in the guest
scripts/vm/vm.sh ssh 'sudo pacman -Syu --noconfirm'
scripts/vm/vm.sh down
scripts/vm/vm.sh reset           # discard the guest disk, keep the base image
scripts/vm/vm.sh status
scripts/vm/vm.sh monitor 'sendkey meta_l'
scripts/vm/vm.sh shot /tmp/vm.png
scripts/vm/vm.sh serial          # follow the boot log
```

`up --graphical` additionally attaches a virtio GPU and a VNC server on
`127.0.0.1:5901` (use any VNC viewer, or `virt-viewer`), which is what a real
Plasma/GNOME login needs later. The QEMU monitor listens on `127.0.0.1:4444`;
`monitor` and `shot` use it to send keystrokes and capture the console without a
VNC client (requires ImageMagick's `convert` on the host).

Defaults: 2 vCPU, 3 GB RAM, 25 GB qcow2 overlay, SSH on `127.0.0.1:2222`, user
`sveto` with passwordless sudo. On first `up`, a throwaway ed25519 key is
generated at `$VM_DIR/id_ed25519` (never your personal key, which may have a
passphrase). Override the key with `DESWITCH_VM_SSH_KEY`; also
`DESWITCH_VM_DIR`, `DESWITCH_VM_SSH_PORT`, `DESWITCH_VM_MEM`,
`DESWITCH_VM_CPUS` or `DESWITCH_VM_DISK`.

State: `~/vms/deswitch-vm/` (on ext4, not the btrfs root) holds the pristine
cloud image, the overlay, the seed, the serial log and the pid file. `reset`
removes the overlay and seed only.

## Security

The seed enables passwordless sudo and SSH key login for a throwaway test user.
The VM has no inbound network beyond the host-forwarded SSH port and must not be
used for anything else. `vm.sh reset` is the way to throw it away.

## Testing the GUI and polkit in the seat

A process started over SSH is not part of the graphical session, so polkit's
`allow_active` rule does not apply to it. For seat tests:

1. `vm.sh up --graphical` and install a desktop (sddm + Plasma works).
2. Enable sddm autologin in `/etc/sddm.conf.d/autologin.conf`.
3. Drop a launcher in `~/.config/autostart/` so the GUI starts inside the
   session.
4. Drive it over VNC on `127.0.0.1:5901` (for example with `vncdotool`), or use
   `vm.sh monitor 'sendkey ...'`; `vm.sh shot` captures the framebuffer.

The polkit agent (`polkit-kde-agent`) is part of the KDE core profile and starts
with Plasma. Hyprland installs `hyprpolkitagent` but does not start it; run
`/usr/lib/hyprpolkitagent/hyprpolkitagent &` from a terminal in the seat (or add
it as `exec-once`) before testing authentication there.

The packaged `org.deswitch.helper` action allows only the active seat session
(`allow_inactive=no`), so `deswitch install` over SSH is denied by polkit. Run
it from the seat, or use the VM-only sudo fallback in `runVM.md`. The CLI now
passes the plan with `--plan FILE` and starts `pkttyagent` in a text session,
but a text agent cannot override an inactive-session denial.
