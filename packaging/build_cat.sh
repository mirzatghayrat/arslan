#!/bin/bash
# Build the desktop cat (desktop/cat, a copy of github.com/mirzatghayrat/comma) into a signed helper app bundle.
#   build_cat.sh <out_dir> <version>
# Produces <out_dir>/ArslanCat.app. With APPLE_SIGNING_IDENTITY set, signs it with hardened runtime and a timestamp.
set -euo pipefail
OUT=$1; VERSION=$2
HERE=$(cd "$(dirname "$0")" && pwd)
APP="$OUT/ArslanCat.app"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
# Comma is the project's name; the cat is Arslan's. build.sh signs him, checks the signature and runs his self-test, once.
BUNDLE_ID=com.arslan.desktop.cat BUNDLE_NAME="Arslan Cat" VERSION="$VERSION" SIGN_IDENTITY="${APPLE_SIGNING_IDENTITY:-}" \
  "$HERE/../desktop/cat/build.sh" "$WORK"
mkdir -p "$OUT"
rm -rf "$APP"
mv "$WORK/Comma.app" "$APP"
