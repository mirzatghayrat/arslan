#!/bin/bash
# Build the cat into a Mac app:  ./build.sh [out_dir]   (default: build)
# Needs the Xcode command line tools. BUNDLE_ID and VERSION can be set from outside; signing is ad hoc unless
# SIGN_IDENTITY names a Developer ID, which also turns on the hardened runtime and a timestamp.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=${1:-$HERE/build}
APP="$OUT/Comma.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
# One page, every script in it, in this order: each file builds on the ones before it.
{
  sed '/^\/\*CODE\*\/$/,$d' "$HERE/mac/desk.html"
  for f in core shader poses body life spots scenes tricks play view habit things doze small near desk; do cat "$HERE/src/$f.js"; done
  sed '1,/^\/\*CODE\*\/$/d' "$HERE/mac/desk.html"
} > "$APP/Contents/Resources/desk.html"
cp "$HERE/mac/comma.icns" "$APP/Contents/Resources/"
sed -e "s/__ID__/${BUNDLE_ID:-io.github.mirzatghayrat.comma}/" -e "s/__VERSION__/${VERSION:-1.0.0}/g" "$HERE/mac/Info.plist" > "$APP/Contents/Info.plist"
plutil -lint "$APP/Contents/Info.plist" > /dev/null
swiftc -O -target "$(uname -m)-apple-macosx11.0" -o "$APP/Contents/MacOS/Comma" "$HERE/mac/main.swift"
if [ -n "${SIGN_IDENTITY:-}" ]; then
  codesign --force --sign "$SIGN_IDENTITY" --timestamp --options runtime "$APP"
else
  codesign --force --sign - "$APP"
fi
codesign --verify --strict "$APP"
"$APP/Contents/MacOS/Comma" --selftest
echo "$APP"
