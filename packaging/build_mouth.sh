#!/bin/bash
# Build arslan-mouth, the voice of a call that is made on this Mac, with the library it needs.
#   build_mouth.sh <out_dir>
# Produces <out_dir>: the program, its sandbox rules, ONNX Runtime's library with its licences, and `macos`, the lowest macOS
# that library runs on. The voice itself is not in it: that is a download of the user's own. With APPLE_SIGNING_IDENTITY set,
# everything is signed for notarization.
set -euo pipefail
OUT=$1
HERE=$(cd "$(dirname "$0")" && pwd)
VERSION=1.32.0
SHA256=8ddca23f532b9d4fbb279ba9b08dab6c0ac94fdc9aec2eb44a1db7049216c043
NAME="onnxruntime-osx-arm64-$VERSION"
ARCHIVE="$HERE/build/$NAME.tgz"
matches() { [ "$(shasum -a 256 "$1" | cut -d' ' -f1)" = "$SHA256" ]; }

mkdir -p "$HERE/build"
if [ ! -f "$ARCHIVE" ] || ! matches "$ARCHIVE"; then
  curl --fail --location --silent --show-error --retry 3 --proto '=https' --proto-redir '=https' -o "$ARCHIVE.part" \
    "https://github.com/microsoft/onnxruntime/releases/download/v$VERSION/$NAME.tgz"
  matches "$ARCHIVE.part" || { echo "ERROR: $NAME.tgz is not the pinned file" >&2; exit 1; }
  mv "$ARCHIVE.part" "$ARCHIVE"
fi

FROM=$(mktemp -d)
trap 'rm -rf "$FROM"' EXIT
tar -xzf "$ARCHIVE" --strip-components 1 -C "$FROM"
rm -rf "$OUT"
mkdir -p "$OUT/licenses"
# Under the name the program will look for, which is the one the library says it has.
LIBRARY=$(otool -D "$FROM/lib/libonnxruntime.dylib" | tail -1)
cp "$FROM/lib/libonnxruntime.dylib" "$OUT/${LIBRARY##*/}"
# The lowest macOS the library runs on, for the app: it offers the download to no Mac below it (kokoro.lowest_macos).
otool -l "$FROM/lib/libonnxruntime.dylib" | awk '/LC_BUILD_VERSION/ {found = 1} found && $1 == "minos" {print $2; exit}' > "$OUT/macos"
grep -Eq '^[0-9]+\.[0-9]+$' "$OUT/macos" || { echo "ERROR: ONNX Runtime $VERSION does not say which macOS it needs" >&2; exit 1; }
cp "$FROM/LICENSE" "$FROM/ThirdPartyNotices.txt" "$OUT/licenses/"
cp "$HERE/listen/mouth/mouth.sb" "$OUT/mouth.sb"
clang -O2 -Wall -Wextra -Werror -target arm64-apple-macos11.0 -I"$FROM/include" -o "$OUT/arslan-mouth" \
  "$HERE/listen/mouth/mouth.c" "$OUT/${LIBRARY##*/}" -Wl,-rpath,@loader_path
test -x "$OUT/arslan-mouth" || { echo "ERROR: the voice of a call did not build" >&2; exit 1; }

if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then
  # The library first. No entitlements: both carry the app's own team, so library validation stays on.
  for f in "$OUT"/*.dylib "$OUT/arslan-mouth"; do
    codesign --force --sign "$APPLE_SIGNING_IDENTITY" --timestamp --options runtime "$f"
  done
fi
