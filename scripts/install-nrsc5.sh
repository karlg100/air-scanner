#!/bin/bash
# Build and install nrsc5 (github.com/theori-io/nrsc5, GPL-3), which decodes HD Radio. Optional: without it the scanner
# still reads RDS. It runs as a separate program and never opens the dongle itself.
set -euo pipefail
VERSION="${NRSC5_VERSION:-v3.3.0}"; SRC="${NRSC5_SRC:-$HOME/nrsc5}"
if command -v nrsc5 >/dev/null; then echo "nrsc5 is already installed: $(command -v nrsc5)"; exit 0; fi
sudo apt-get install -y -q git build-essential cmake autoconf automake libtool patch libao-dev libfftw3-dev librtlsdr-dev
[ -d "$SRC" ] || git clone -q --depth 1 -b "$VERSION" https://github.com/theori-io/nrsc5 "$SRC"
neon=OFF; case "$(uname -m)" in aarch64|armv7l) neon=ON;; esac
mkdir -p "$SRC/build"; cd "$SRC/build"
cmake -DUSE_NEON="$neon" .. >/dev/null
nice make -j2
sudo make install >/dev/null; sudo ldconfig
echo "installed $(command -v nrsc5). Restart the receivers to use it: sudo systemctl restart airscan-rx"
