#!/usr/bin/env bash
# Build a pacman package from the current commit.
#
#   scripts/package.sh                 # normal build (needs the makedepends)
#   scripts/package.sh --nodeps        # build on a host with the tools on PATH
#
# makepkg wants the sources next to the PKGBUILD, so this archives HEAD into a
# temporary staging directory, copies packaging/* and LICENSE in, runs makepkg
# there and copies the resulting package into dist/. The working tree must be
# clean: the package is built from HEAD, not from uncommitted edits.
set -euo pipefail

ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
PKG_DIR=$ROOT/packaging

die() { echo "package: $*" >&2; exit 1; }

VERSION=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$ROOT/src/deswitch/__init__.py")
[[ -n $VERSION ]] || die "cannot read the version from src/deswitch/__init__.py"
PKGVER=$(sed -n 's/^pkgver=\(.*\)$/\1/p' "$PKG_DIR/PKGBUILD")
[[ $PKGVER == "$VERSION" ]] || die "PKGBUILD pkgver=$PKGVER, source version=$VERSION"

if ! git -C "$ROOT" diff --quiet || ! git -C "$ROOT" diff --cached --quiet; then
    die "working tree has uncommitted changes; commit or stash them first"
fi

STAGE=$(mktemp -d "${TMPDIR:-/tmp}/deswitch-pkg.XXXXXX")
trap 'rm -rf "$STAGE"' EXIT

git -C "$ROOT" archive --format=tar.gz --prefix="deswitch-$VERSION/" \
    -o "$STAGE/deswitch-$VERSION.tar.gz" HEAD
cp "$PKG_DIR/PKGBUILD" "$PKG_DIR/deswitch.desktop" "$PKG_DIR/deswitch.svg" \
    "$PKG_DIR/org.deswitch.policy" "$ROOT/LICENSE" "$STAGE/"

(cd "$STAGE" && makepkg --force --cleanbuild "$@")

mkdir -p "$ROOT/dist"
cp "$STAGE"/*.pkg.tar.zst "$ROOT/dist/"
echo "package: wrote $(basename "$STAGE"/*.pkg.tar.zst) to dist/"
