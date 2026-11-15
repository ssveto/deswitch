#!/usr/bin/env bash
# Headless Arch VM for exercising deswitch against real packages.
#
#   scripts/vm/vm.sh up [--graphical]   create/start, wait for ssh
#   scripts/vm/vm.sh down               stop
#   scripts/vm/vm.sh reset              stop and recreate the disk (keeps the base image)
#   scripts/vm/vm.sh status             pid + ssh reachability
#   scripts/vm/vm.sh ssh [cmd...]       run a command as the VM user
#   scripts/vm/vm.sh monitor <command>  send one QEMU monitor command (sendkey, screendump)
#   scripts/vm/vm.sh shot [file.png]    screenshot the VM console
#   scripts/vm/vm.sh serial             follow the serial console log
#
# State lives in $DESWITCH_VM_DIR (default ~/vms/deswitch-vm): the pristine
# cloud image, a qcow2 overlay, the cloud-init seed, the serial log and the pid
# file. The overlay is on ext4 (~/vms), not on the btrfs root.
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
VM_DIR=${DESWITCH_VM_DIR:-$HOME/vms/deswitch-vm}
IMAGE_URL=${DESWITCH_VM_IMAGE_URL:-https://geo.mirror.pkgbuild.com/images/latest/Arch-Linux-x86_64-cloudimg.qcow2}
BASE=$VM_DIR/arch-cloudimg.qcow2
DISK=$VM_DIR/deswitch.qcow2
SEED=$VM_DIR/seed.img
SERIAL=$VM_DIR/serial.log
PIDFILE=$VM_DIR/qemu.pid
KNOWN_HOSTS=$VM_DIR/known_hosts
SSH_KEY=${DESWITCH_VM_SSH_KEY:-$VM_DIR/id_ed25519}
SSH_PORT=${DESWITCH_VM_SSH_PORT:-2222}
VM_MEM=${DESWITCH_VM_MEM:-3G}
VM_CPUS=${DESWITCH_VM_CPUS:-2}
DISK_SIZE=${DESWITCH_VM_DISK:-25G}
MONITOR_PORT=${DESWITCH_VM_MONITOR_PORT:-4444}

die() { echo "vm: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "missing $1 (sudo pacman -S --needed qemu-full)"; }

running() {
    [[ -f $PIDFILE ]] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null
}

fetch() {
    need curl
    mkdir -p "$VM_DIR"
    [[ -f $BASE ]] && return
    echo "downloading $IMAGE_URL"
    curl -L --fail --retry 2 -o "$BASE.part" "$IMAGE_URL"
    mv "$BASE.part" "$BASE"
}

make_seed() {
    need mformat
    need mcopy
    need ssh-keygen
    if [[ ! -f $SSH_KEY ]]; then
        echo "generating throwaway key $SSH_KEY"
        ssh-keygen -q -t ed25519 -N "" -C deswitch-vm -f "$SSH_KEY"
    fi
    local pub=$SSH_KEY.pub
    [[ -f $pub ]] || die "no public key at $pub (set DESWITCH_VM_SSH_KEY)"
    local user_data=$VM_DIR/user-data
    sed "s|@SSH_KEY@|$(cat "$pub")|" "$SCRIPT_DIR/user-data.tmpl" >"$user_data"
    mkdir -p "$VM_DIR"
    rm -f "$SEED"
    truncate -s 2M "$SEED"
    mformat -i "$SEED" -v CIDATA ::
    mcopy -i "$SEED" "$user_data" ::
    mcopy -i "$SEED" "$SCRIPT_DIR/meta-data" ::
}

make_disk() {
    need qemu-img
    fetch
    [[ -f $DISK ]] && return
    qemu-img create -f qcow2 -F qcow2 -b "$BASE" "$DISK" "$DISK_SIZE"
}

ssh_opts=(
    -i "$SSH_KEY"
    -p "$SSH_PORT"
    -o StrictHostKeyChecking=no
    -o UserKnownHostsFile="$KNOWN_HOSTS"
    -o ConnectTimeout=3
    -o LogLevel=ERROR
)

wait_for_ssh() {
    local tries=${DESWITCH_VM_BOOT_TRIES:-150}
    for _ in $(seq 1 "$tries"); do
        if ssh "${ssh_opts[@]}" sveto@127.0.0.1 true 2>/dev/null; then
            echo "ready: ssh -p $SSH_PORT sveto@127.0.0.1"
            return 0
        fi
        sleep 2
    done
    echo "vm: ssh did not come up; see $SERIAL" >&2
    return 1
}

cmd_up() {
    local graphical=0
    [[ ${1:-} == --graphical ]] && graphical=1
    need qemu-system-x86_64
    make_disk
    make_seed
    if running; then
        echo "already running (pid $(cat "$PIDFILE"))"
        wait_for_ssh
        return
    fi
    : >"$SERIAL"
    local display=(-display none)
    if ((graphical)); then
        # VNC on 127.0.0.1:5901, plus a virtio GPU for a real session later.
        display=(-vnc 127.0.0.1:1 -device virtio-vga)
    fi
    qemu-system-x86_64 \
        -name deswitch-vm \
        -enable-kvm -cpu host -smp "$VM_CPUS" -m "$VM_MEM" \
        -drive "file=$DISK,if=virtio,format=qcow2,cache=writeback,discard=unmap" \
        -drive "file=$SEED,if=virtio,format=raw,readonly=on" \
        -netdev "user,id=net0,hostfwd=tcp:127.0.0.1:$SSH_PORT-:22" \
        -device virtio-net-pci,netdev=net0 \
        "${display[@]}" -serial "file:$SERIAL" \
        -monitor "tcp:127.0.0.1:$MONITOR_PORT,server,nowait" \
        -pidfile "$PIDFILE" -daemonize
    echo "booted (pid $(cat "$PIDFILE")); waiting for ssh on 127.0.0.1:$SSH_PORT"
    if ((graphical)); then
        echo "vnc: 127.0.0.1:5901"
    fi
    wait_for_ssh
}

cmd_down() {
    if running; then
        local pid
        pid=$(cat "$PIDFILE")
        kill "$pid" 2>/dev/null || true
        for _ in $(seq 1 20); do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.5
        done
        kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$PIDFILE"
    echo "stopped"
}

cmd_reset() {
    cmd_down
    rm -f "$DISK" "$SEED" "$KNOWN_HOSTS" "$SERIAL"
    cmd_up
}

cmd_status() {
    if running; then
        echo "running (pid $(cat "$PIDFILE"))"
    else
        echo "not running"
    fi
    if ssh "${ssh_opts[@]}" sveto@127.0.0.1 true 2>/dev/null; then
        echo "ssh ok on 127.0.0.1:$SSH_PORT"
    else
        echo "ssh unavailable on 127.0.0.1:$SSH_PORT"
    fi
}

cmd_ssh() {
    exec ssh "${ssh_opts[@]}" sveto@127.0.0.1 "$@"
}

cmd_monitor() {
    # One QEMU monitor command, e.g. sendkey meta_l or screendump /tmp/x.ppm.
    [[ $# -gt 0 ]] || die "usage: $0 monitor <command>"
    python3 - "$MONITOR_PORT" "$*" <<'PY'
import socket
import sys
import time

port = int(sys.argv[1])
command = sys.argv[2]
with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
    sock.settimeout(0.5)
    try:
        sock.recv(4096)
    except TimeoutError:
        pass
    sock.sendall((command + "\n").encode())
    time.sleep(0.2)
    chunks = []
    while True:
        try:
            data = sock.recv(4096)
        except TimeoutError:
            break
        if not data:
            break
        chunks.append(data)
sys.stdout.write(b"".join(chunks).decode("utf-8", "replace"))
PY
}

cmd_shot() {
    local out=${1:-/tmp/deswitch-vm.png}
    local ppm=${out%.png}.ppm
    need convert
    cmd_monitor "screendump $ppm" >/dev/null
    convert "$ppm" "$out"
    echo "$out"
}

cmd_serial() {
    [[ -f $SERIAL ]] || die "no serial log yet; run $0 up"
    exec tail -n 200 -f "$SERIAL"
}

case ${1:-} in
    up) shift; cmd_up "$@" ;;
    down) cmd_down ;;
    reset) cmd_reset ;;
    status) cmd_status ;;
    ssh) shift; cmd_ssh "$@" ;;
    monitor) shift; cmd_monitor "$@" ;;
    shot) shift; cmd_shot "$@" ;;
    serial) cmd_serial ;;
    *)
        sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
        exit 2
        ;;
esac
