#!/usr/bin/env bash
# Check a packaged Booth.app stands on its own and stays in its sandbox:
#  1. its Python runs the test suite in a sandbox that can't read /nix or this checkout, so
#     anything the bundle still needs from either fails loudly;
#  2. the app's selftest runs under its App Sandbox with a throwaway library in its container.
#     The speech models and the synthetic test project go inside a scratch copy of the app
#     (the one place outside its container it can read), which is then re-signed.
#   macos/test_bundle.sh [dist/Booth.app]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
SRC_APP="${1:-$ROOT/dist/Booth.app}"
W="$(cd "$(mktemp -d)" && pwd -P)"
trap 'rm -rf "$W"' EXIT
ditto "$SRC_APP" "$W/Booth.app"
A="$W/Booth.app/Contents/Resources"
PY="$A/runtime/bin/python3"
mkdir -p "$A/test-models" "$W/root"
for m in "$ROOT"/models/*.bin; do /bin/cp -c "$m" "$A/test-models/" 2>/dev/null || /bin/cp "$m" "$A/test-models/"; done
cp -R "$ROOT/src" "$ROOT/tests" "$W/root/"
cat > "$W/root/booth" <<SH
#!/bin/sh
export PYTHONPATH="$W/root/src"
exec "$PY" -m booth.cli "\$@"
SH
chmod +x "$W/root/booth"
cat > "$W/deny.sb" <<SB
(version 1)
(allow default)
(deny file-read* (subpath "/nix"))
(deny file-read* (subpath "$(cd "$ROOT" && pwd -P)"))
SB
export BOOTH_BIN="$A/runtime/bin" BOOTH_HOME="$W/root" BOOTH_MODELS="$A/test-models"
fail=0
run() { echo "--- ${*##*/}"; sandbox-exec -f "$W/deny.sb" "$@" || { echo "    FAILED (exit $?)"; fail=1; }; }
cd "$W/root"
if sandbox-exec -f "$W/deny.sb" ls /nix/store >/dev/null 2>&1; then echo "the test sandbox isn't blocking /nix"; exit 1; fi

echo "== 1. bundled runtime, without /nix or the checkout"
run "$PY" -I -c "import urllib.request; urllib.request.urlopen('https://huggingface.co', timeout=30); print('https ok')"
run "$PY" -I -c "import curses, os; os.environ.setdefault('TERM', 'xterm-256color'); curses.setupterm(); print('terminfo ok')"
run "$PY" -I tests/unit_test.py
run "$PY" tests/make_synth.py projects/_synth
run "$PY" -I tests/regression.py projects/_synth
run "$PY" -I tests/edits_test.py projects/_synth

echo "== 2. Booth.app selftest under its App Sandbox"
mkdir -p "$A/test-data/projects"
cp -R "$W/root/projects/_synth" "$A/test-data/projects/"
ENT="$(mktemp)"; codesign -d --entitlements - --xml "$SRC_APP" > "$ENT" 2>/dev/null || true
if [ -s "$ENT" ]; then codesign --force --sign - --entitlements "$ENT" "$W/Booth.app" 2>/dev/null
else codesign --force --sign - "$W/Booth.app" 2>/dev/null; fi
rm -f "$ENT"
"$W/Booth.app/Contents/MacOS/Booth" --selftest -dataPath @tmp -modelsPath "$A/test-models" > "$W/selftest.log" 2>&1 || fail=1
grep -E "^data:|sandbox|FAIL|SELFTEST" "$W/selftest.log" | sed "s#$HOME#~#g"
[ $fail = 0 ] && echo "BUNDLE TEST PASS" || { echo "BUNDLE TEST FAIL"; exit 1; }
