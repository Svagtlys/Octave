#!/usr/bin/env bash
# Build the Octave device host as per-platform single-file executables.
#
# These are OPTIONAL: /api/devices/host.mjs (curl + Node 22) works
# everywhere. The binaries exist for machines without Node, so the
# pairing UI can offer "download and run" with no prerequisites.
#
# Requires bun (https://bun.sh). Outputs ~50-90 MB each into host/dist/,
# which is NOT tracked by git — copy it onto whatever serves your Octave
# instance and point the server at it with OCTAVE_PI_HOST_DIST.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v bun >/dev/null; then
  echo "bun is required (curl -fsSL https://bun.sh/install | bash)" >&2
  exit 1
fi

mkdir -p dist
build() {
  local target="$1" out="$2"
  echo "building ${out} (${target})..."
  bun build --compile --target="${target}" bin/octave-pi-host.js --outfile "dist/${out}"
}

build bun-windows-x64   octave-pi-host-windows-x64.exe
build bun-linux-x64     octave-pi-host-linux-x64
build bun-darwin-arm64  octave-pi-host-darwin-arm64

ls -lh dist
echo
echo "done — serve with:  OCTAVE_PI_HOST_DIST=<repo>/host/dist  (restart Octave)"
