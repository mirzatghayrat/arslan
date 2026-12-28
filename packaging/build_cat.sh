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
BUNDLE_ID=com.arslan.desktop.cat VERSION="$VERSION" "$HERE/../desktop/cat/build.sh" "$WORK"
# Comma is the project's name; the cat is Arslan's.
plutil -replace CFBundleName -string "Arslan Cat" "$WORK/Comma.app/Contents/Info.plist"
if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then
  codesign --force --sign "$APPLE_SIGNING_IDENTITY" --timestamp --options runtime "$WORK/Comma.app"
else
  codesign --force --sign - "$WORK/Comma.app"
fi
codesign --verify --strict "$WORK/Comma.app"
mkdir -p "$OUT"
rm -rf "$APP"
mv "$WORK/Comma.app" "$APP"
"$APP/Contents/MacOS/Comma" --selftest
