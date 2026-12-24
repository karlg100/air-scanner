#!/bin/bash
# Build a current rtl_433 for the scanner: distributions ship one that is years old and knows fewer devices.
#   scripts/build-rtl433.sh [destination, default ~/air-scanner/tools/rtl_433]
# Only the file and pipe input the scanner uses is built in, so a compiler and cmake are all it needs; about a minute on a
# Pi 5. Does nothing when the destination is already this version. The scanner prefers this file over the packaged rtl_433.
set -euo pipefail
VERSION=25.12
COMMIT=ea7d504877df751a202432d47dbb0c425ab0a93c
DEST="${1:-$HOME/air-scanner/tools/rtl_433}"
if [ -x "$DEST" ] && "$DEST" -V 2>&1 | grep -q "version $VERSION"; then echo "rtl_433 $VERSION is already there"; exit 0; fi
if command -v apt-get >/dev/null && ! { command -v cmake && command -v cc && command -v git; } >/dev/null; then
  sudo apt-get install -y -q cmake gcc make git >/dev/null
fi
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
git -c advice.detachedHead=false clone -q --depth 1 --branch "$VERSION" https://github.com/merbanan/rtl_433 "$T/src"
[ "$(git -C "$T/src" rev-parse HEAD)" = "$COMMIT" ] || { echo "rtl_433 $VERSION is not the expected commit; not building it"; exit 1; }
cmake -S "$T/src" -B "$T/b" -DCMAKE_BUILD_TYPE=Release -DENABLE_RTLSDR=OFF -DENABLE_SOAPYSDR=OFF -DENABLE_OPENSSL=OFF \
  -DBUILD_TESTING=OFF >"$T/log" 2>&1 || { tail -20 "$T/log"; exit 1; }
nice make -C "$T/b" -j"$(nproc)" rtl_433 >"$T/log" 2>&1 || { tail -20 "$T/log"; exit 1; }
mkdir -p "$(dirname "$DEST")"
install -m 755 "$T/b/src/rtl_433" "$DEST.new"
"$DEST.new" -V >/dev/null 2>&1
mv "$DEST.new" "$DEST"
echo "rtl_433 $VERSION -> $DEST"
