#!/usr/bin/env bash
# One command to refresh the Molly&Cody app keys.
#
# It sets up a throwaway rooted Android emulator, installs the Molly&Cody app
# from the two APK/APKs you point it at, starts frida-server, and runs
# extract.py to rewrite custom_components/mollycody_feeder/app_keys.json.
#
# You only need this if a Molly&Cody app update ever breaks the account login.
#
# Usage:
#   tools/extract_keys/run.sh /path/to/base.apk /path/to/split_config.arm64_v8a.apk
#
# Requirements: Android command-line tools + emulator in $ANDROID_SDK_ROOT
# (or ~/Android/Sdk), Python 3 with `pip install frida-tools`, and the two
# Molly&Cody APK files (export them from a phone that has the app, e.g. with
# `adb shell pm path and.mollycody.app01` then `adb pull`).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${ANDROID_SDK_ROOT:-${ANDROID_HOME:-$HOME/Android/Sdk}}"
export ANDROID_SDK_ROOT="$SDK" ANDROID_HOME="$SDK" PATH="$SDK/platform-tools:$SDK/emulator:$SDK/cmdline-tools/latest/bin:$PATH"
AVD="mollycody_extract"
IMAGE="system-images;android-30;google_apis;x86_64"
FRIDA_VER="${FRIDA_VERSION:-16.7.19}"

if [ "$#" -lt 1 ]; then
  echo "Usage: $0 base.apk [split_config.arm64_v8a.apk ...]" >&2
  exit 2
fi
for apk in "$@"; do [ -f "$apk" ] || { echo "APK not found: $apk" >&2; exit 2; }; done
command -v frida >/dev/null || { echo "Install frida-tools first: pip install frida-tools==13.7.1 'frida==${FRIDA_VER}'" >&2; exit 2; }

echo "== 1/5 Android SDK packages"
yes | sdkmanager --licenses >/dev/null 2>&1 || true
sdkmanager --install "platform-tools" "emulator" "$IMAGE" >/dev/null

echo "== 2/5 Emulator ($AVD)"
if ! avdmanager list avd -c 2>/dev/null | grep -qx "$AVD"; then
  echo no | avdmanager create avd -n "$AVD" -k "$IMAGE" --force >/dev/null
fi
if ! adb devices | grep -q emulator-; then
  nohup emulator -avd "$AVD" -no-snapshot -no-boot-anim -gpu auto -memory 4096 >/tmp/mollycody_emulator.log 2>&1 &
  adb wait-for-device
fi
until [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; do sleep 2; done
adb root >/dev/null; sleep 2; adb wait-for-device
echo "   emulator ready"

echo "== 3/5 Install the app"
adb install-multiple -r "$@" >/dev/null || adb install -r "$1" >/dev/null
echo "   installed"

echo "== 4/5 frida-server $FRIDA_VER"
ARCH="$(adb shell getprop ro.product.cpu.abi | tr -d '\r')"
case "$ARCH" in x86_64) FA=x86_64;; x86) FA=x86;; arm64*) FA=arm64;; *) FA=x86_64;; esac
BIN="/tmp/frida-server-${FRIDA_VER}-${FA}"
if [ ! -f "$BIN" ]; then
  echo "   downloading frida-server ${FRIDA_VER} ($FA)"
  curl -fsSL "https://github.com/frida/frida/releases/download/${FRIDA_VER}/frida-server-${FRIDA_VER}-android-${FA}.xz" | xz -d > "$BIN"
fi
adb push "$BIN" /data/local/tmp/frida-server >/dev/null
adb shell chmod 755 /data/local/tmp/frida-server
adb shell "pkill -f frida-server" 2>/dev/null || true
adb shell "nohup /data/local/tmp/frida-server >/dev/null 2>&1 &"
sleep 3
echo "   running"

echo "== 5/5 Extract keys"
echo "   If the app asks, accept the terms and log in with any Molly&Cody account."
python3 "$HERE/extract.py" "$@" 2>/dev/null || python3 "$HERE/extract.py"
