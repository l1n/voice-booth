#!/usr/bin/env bash
# Build Booth.app with Xcode's Swift toolchain (no Xcode project needed). It runs the pipeline from
# this checkout; macos/package.sh makes a standalone copy that carries its own runtime.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
APP="${1:-$ROOT/Booth.app}"      # where to build it (default: next to the repo)
export DEVELOPER_DIR="${DEVELOPER_DIR_XCODE:-/Applications/Xcode.app/Contents/Developer}"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
xcrun --sdk macosx swiftc -O -swift-version 5 -target arm64-apple-macos14.0 -parse-as-library \
  "$HERE"/Sources/*.swift -o "$APP/Contents/MacOS/Booth" 2>&1 | grep -v "unhandled Platform key" || true
test -x "$APP/Contents/MacOS/Booth"
cp "$HERE/Info.plist" "$APP/Contents/Info.plist"

# app icon: drawn by icon/MakeIcon.swift, rebuilt only when that file changes
ICON_CACHE="$HERE/.icon-cache"
if [ ! -f "$ICON_CACHE/AppIcon.icns" ] || [ "$HERE/icon/MakeIcon.swift" -nt "$ICON_CACHE/AppIcon.icns" ]; then
  rm -rf "$ICON_CACHE"; mkdir -p "$ICON_CACHE/AppIcon.iconset"
  xcrun --sdk macosx swiftc -O -target arm64-apple-macos14.0 "$HERE/icon/MakeIcon.swift" -o "$ICON_CACHE/MakeIcon" 2>&1 \
    | grep -v "unhandled Platform key" || true
  "$ICON_CACHE/MakeIcon" "$ICON_CACHE/icon_1024.png" >/dev/null
  for s in 16 32 128 256 512; do
    sips -z $s $s "$ICON_CACHE/icon_1024.png" --out "$ICON_CACHE/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
    d=$((s * 2))
    sips -z $d $d "$ICON_CACHE/icon_1024.png" --out "$ICON_CACHE/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICON_CACHE/AppIcon.iconset" -o "$ICON_CACHE/AppIcon.icns"
fi
cp "$ICON_CACHE/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
codesign --force --sign - "$APP" >/dev/null
echo "built $APP"
