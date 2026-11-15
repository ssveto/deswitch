#!/usr/bin/env bash
# Prepare the test VM: upgrade, install pip, install the built wheel.
#
#   scripts/vm/provision.sh            # boot if needed, upgrade, install wheel
#   scripts/vm/provision.sh --no-sync  # skip the full system upgrade
#
# The wheel is streamed over SSH, so no shared folder or scp configuration is
# needed. The VM is throwaway; installing into the system Python is deliberate.
set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
REPO=$(cd -- "$SCRIPT_DIR/../.." && pwd)
VM=$SCRIPT_DIR/vm.sh
WHEEL=$REPO/dist/deswitch-0.1.0-py3-none-any.whl
SYNC=1
[[ ${1:-} == --no-sync ]] && SYNC=0

"$VM" up

if ((SYNC)); then
    echo "==> system upgrade"
    "$VM" ssh 'sudo pacman -Syu --noconfirm --needed'
fi

echo "==> pip"
"$VM" ssh 'sudo pacman -S --noconfirm --needed python-pip'

if [[ ! -f $WHEEL ]]; then
    echo "==> building wheel"
    (cd "$REPO" && .venv/bin/python -m build --wheel --outdir dist >/dev/null)
fi

echo "==> installing $(basename "$WHEEL")"
REMOTE=/tmp/$(basename "$WHEEL")
"$VM" ssh "cat > $REMOTE" <"$WHEEL"
"$VM" ssh "sudo python -m pip install --break-system-packages --force-reinstall $REMOTE"

echo "==> smoke"
"$VM" ssh 'deswitch --version && deswitch detect'
