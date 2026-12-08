#!/usr/bin/env bash
# Build a standalone Booth.app in dist/ that carries its own runtime (Python, whisper.cpp,
# ffmpeg), and a zip of it to share. The speech models download on first launch.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
DIST="$ROOT/dist"
APP="$DIST/Booth.app"
nix build "$ROOT#runtime" -o "$ROOT/result"
CACERT="$(nix build --no-link --print-out-paths --inputs-from "$ROOT" nixpkgs#cacert)/etc/ssl/certs/ca-bundle.crt"
mkdir -p "$DIST"
"$HERE/build.sh" "$APP" >/dev/null
"$ROOT/result/bin/python3" -I "$HERE/bundle_runtime.py" "$ROOT" "$APP" "$CACERT"
codesign --force --sign - --entitlements "$HERE/Booth.entitlements" "$APP"
rm -f "$DIST/Booth-macos-arm64.zip"
ditto -c -k --keepParent "$APP" "$DIST/Booth-macos-arm64.zip"
du -sh "$APP" "$DIST/Booth-macos-arm64.zip"
