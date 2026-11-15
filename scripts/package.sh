#!/usr/bin/env bash
# Build a pacman package from the current commit.
#
#   scripts/package.sh                     # verify checksums, then build
#   scripts/package.sh --update-checksums  # rewrite sha256sums, commit, re-run
#   scripts/package.sh --nodeps            # extra arguments go to makepkg
#
# The source archive is built deterministically from the tracked build inputs
# (pyproject.toml, README.md, LICENSE, src/) with fixed mtimes and owners, so its
# checksum depends only on those files. That lets packaging/PKGBUILD pin a real
# sha256 instead of SKIP while the packaging files can still change. A source
# change makes the build fail until `--update-checksums` rewrites the line.
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
PKG_DIR=$ROOT/packaging
PKGBUILD=$PKG_DIR/PKGBUILD
UPDATE=0
MAKEPKG_ARGS=()

die() { echo "package: $*" >&2; exit 1; }

for arg in "$@"; do
    case $arg in
        --update-checksums) UPDATE=1 ;;
        *) MAKEPKG_ARGS+=("$arg") ;;
    esac
done

VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/src/deswitch/__init__.py")
[[ -n $VERSION ]] || die "cannot read the version from src/deswitch/__init__.py"
PKGVER=$(sed -n 's/^pkgver=\(.*\)$/\1/p' "$PKGBUILD")
PKGNAME=$(sed -n 's/^pkgname=\(.*\)$/\1/p' "$PKGBUILD")
[[ $PKGVER == "$VERSION" ]] || die "PKGBUILD pkgver=$PKGVER, source version=$VERSION"
[[ -n $PKGNAME ]] || die "cannot read pkgname from packaging/PKGBUILD"
NAME=$PKGNAME-$PKGVER

if ! git -C "$ROOT" diff --quiet || ! git -C "$ROOT" diff --cached --quiet; then
    die "working tree has uncommitted changes; commit or stash them first"
fi

STAGE=$(mktemp -d "${TMPDIR:-/tmp}/deswitch-pkg.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT
TARBALL=$STAGE/$NAME.tar.gz

# Deterministic archive: sorted, fixed mtime/owner, no gzip filename or time.
git -C "$ROOT" ls-files -z -- pyproject.toml README.md LICENSE src |
    tar --create --file - --directory "$ROOT" --null --files-from - \
        --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
        --mode=u+rw,go+r --transform "s|^|$NAME/|" |
    gzip -n >"$TARBALL"

SOURCE_SUM=$(sha256sum "$TARBALL" | cut -d' ' -f1)
STATIC_SUMS=$(sha256sum "$PKG_DIR/deswitch.desktop" "$PKG_DIR/deswitch.svg" \
    "$PKG_DIR/org.deswitch.policy" "$ROOT/LICENSE" | cut -d' ' -f1 | tr '\n' ' ')
SUMS="'$SOURCE_SUM' $(printf "'%s' " $STATIC_SUMS)"
SUMS=${SUMS% }

if ((UPDATE)); then
    sed -i "s|^sha256sums=.*|sha256sums=($SUMS)|" "$PKGBUILD"
    echo "package: updated checksums in packaging/PKGBUILD"
    echo "package: commit that change and re-run to build"
    exit 0
fi

EXPECTED=$(sed -n 's/^sha256sums=(\(.*\))$/\1/p' "$PKGBUILD" | tr -d "'" | awk '{print $1}')
[[ -n $EXPECTED ]] || die "cannot read sha256sums[0] from packaging/PKGBUILD"
if [[ $EXPECTED == SKIP ]]; then
    echo "package: warning: sha256sums[0] is SKIP; run --update-checksums before publishing" >&2
elif [[ $EXPECTED != "$SOURCE_SUM" ]]; then
    die "source checksum changed (expected $EXPECTED, got $SOURCE_SUM); run --update-checksums"
fi

cp "$PKGBUILD" "$PKG_DIR/deswitch.desktop" "$PKG_DIR/deswitch.svg" \
    "$PKG_DIR/org.deswitch.policy" "$ROOT/LICENSE" "$TARBALL" "$STAGE/"

(cd "$STAGE" && makepkg --force --cleanbuild "${MAKEPKG_ARGS[@]}")

mkdir -p "$ROOT/dist"
cp "$STAGE"/*.pkg.tar.zst "$ROOT/dist/"
echo "package: wrote $(basename "$STAGE"/*.pkg.tar.zst) to dist/"
