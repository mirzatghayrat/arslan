#!/bin/bash
# Build arslan-ear, the second ear of a call, with the library it needs.
#   build_ear.sh <out_dir>
# Produces <out_dir>: the program, its sandbox rules, transcribe.cpp's libraries and their licences. The model is not in
# it: that is a download of the user's own. With APPLE_SIGNING_IDENTITY set, everything is signed for notarization.
set -euo pipefail
OUT=$1
HERE=$(cd "$(dirname "$0")" && pwd)
VERSION=0.6.0
SHA256=fd0449374270bf29e38669dbb503d9ab646b0ee6f04a6fff208f2e76c41bde2a
NAME="transcribe-native-$VERSION-macos-arm64-metal.tar.gz"
ARCHIVE="$HERE/build/$NAME"
matches() { [ "$(shasum -a 256 "$1" | cut -d' ' -f1)" = "$SHA256" ]; }

mkdir -p "$HERE/build"
if [ ! -f "$ARCHIVE" ] || ! matches "$ARCHIVE"; then
  curl --fail --location --silent --show-error --retry 3 --proto '=https' --proto-redir '=https' -o "$ARCHIVE.part" \
    "https://github.com/handy-computer/transcribe.cpp/releases/download/v$VERSION/$NAME"
  matches "$ARCHIVE.part" || { echo "ERROR: $NAME is not the pinned file" >&2; exit 1; }
  mv "$ARCHIVE.part" "$ARCHIVE"
fi

rm -rf "$OUT"
mkdir -p "$OUT"
tar -xzf "$ARCHIVE" --strip-components 1 -C "$OUT"
rm -f "$OUT/contract.json"
cp "$HERE/listen/ear/ear.sb" "$OUT/ear.sb"
clang -O2 -Wall -Wextra -Werror -target arm64-apple-macos11.0 -o "$OUT/arslan-ear" "$HERE/listen/ear/ear.c" \
  -L"$OUT" -ltranscribe -Wl,-rpath,@loader_path
test -x "$OUT/arslan-ear" || { echo "ERROR: the second ear did not build" >&2; exit 1; }

if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then
  # Libraries first. No entitlements: all carry the app's own team, so library validation stays on.
  for f in "$OUT"/*.dylib "$OUT/arslan-ear"; do
    codesign --force --sign "$APPLE_SIGNING_IDENTITY" --timestamp --options runtime "$f"
  done
fi
