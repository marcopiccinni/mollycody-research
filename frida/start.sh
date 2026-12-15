#!/usr/bin/env bash
# Start emulator (if needed), frida-server 16 and the Molly&Cody app with the hooks.
# Usage: frida/start.sh [capture-name]
set -euo pipefail

HERE="$(cd "$(dirname "$0")/.." && pwd)"
SDK="$HOME/Android/Sdk"
export ANDROID_SDK_ROOT="$SDK" ANDROID_HOME="$SDK" PATH="$SDK/platform-tools:$PATH"
NAME="${1:-session-$(date +%Y%m%d-%H%M%S)}"
PKG="and.mollycody.app01"

if ! adb devices | grep -q "emulator-5554"; then
  echo "Starting emulator..."
  nohup "$SDK/emulator/emulator" -avd mc30 -no-snapshot-save -no-boot-anim -gpu auto -memory 4096 \
    > "$HERE/captures/emulator.log" 2>&1 &
  adb wait-for-device
fi
until [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; do sleep 2; done
echo "Emulator booted."

adb root >/dev/null 2>&1 || true
sleep 2
adb wait-for-device
if ! adb shell "ps -A" | grep -q frida-server16; then
  adb shell "nohup /data/local/tmp/frida-server16 -D >/dev/null 2>&1 &"
  sleep 3
fi
echo "frida-server running."

adb shell am force-stop "$PKG"
# runner.py injects the hooks into every app process (main + ':monitor'...).
exec "$HERE/.venv16/bin/python" "$HERE/frida/runner.py" "$HERE/captures/$NAME.jsonl"
