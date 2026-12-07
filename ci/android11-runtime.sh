#!/usr/bin/env bash
# Isolated infrastructure readiness check. No OEM files or physical devices.
set -euo pipefail
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_OS:-}" = Linux
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"
export ANDROID_HOME="$sdk" ANDROID_SDK_ROOT="$sdk"
export ANDROID_AVD_HOME="$RUNNER_TEMP/p555-avd"
mkdir -p "$ANDROID_AVD_HOME"
test -c /dev/kvm
sudo chmod a+rw /dev/kvm
manager="$sdk/cmdline-tools/latest/bin/sdkmanager"
if [ ! -x "$manager" ]; then manager="$(command -v sdkmanager)"; fi
avdmanager="$(dirname "$manager")/avdmanager"
test -x "$avdmanager"
image='system-images;android-30;default;x86_64'
(
  set +o pipefail
  yes | "$manager" --licenses >/dev/null
  yes | "$manager" "platform-tools" "emulator" "$image"
)
emulator="$sdk/emulator/emulator"
adb="$sdk/platform-tools/adb"
"$emulator" -accel-check
"$adb" start-server
test -z "$("$adb" devices | awk 'NR>1 && NF {print $1}')"
printf 'no\n' | "$avdmanager" create avd --force --name isolated-api30 --package "$image"
avd="$ANDROID_AVD_HOME/isolated-api30.avd/config.ini"
test -f "$avd"
python3 - "$avd" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
updates = {"hw.lcd.width":"768", "hw.lcd.height":"1024", "hw.lcd.density":"160",
           "hw.ramSize":"2048", "hw.cpu.ncore":"2"}
lines = [line for line in p.read_text().splitlines() if line.partition("=")[0].strip() not in updates]
p.write_text("\n".join(lines + [f"{k}={v}" for k,v in updates.items()]) + "\n")
PY
serial=emulator-5554
"$emulator" -avd isolated-api30 -port 5554 -no-window -no-audio -no-boot-anim -no-snapshot -gpu swiftshader_indirect -accel on >"$RUNNER_TEMP/emulator.log" 2>&1 &
pid=$!
cleanup() {
  rc=$?
  trap - EXIT
  timeout 10 "$adb" -s "$serial" emu kill || true
  kill "$pid" 2>/dev/null || true
  if [ "$rc" -ne 0 ]; then tail -100 "$RUNNER_TEMP/emulator.log" || true; fi
  exit "$rc"
}
trap cleanup EXIT
booted=0
for i in $(seq 1 150); do
  kill -0 "$pid"
  ready="$(timeout 5 "$adb" -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
  if [ "$ready" = 1 ]; then booted=1; break; fi
  sleep 2
done
test "$booted" = 1
api="$(timeout 15 "$adb" -s "$serial" shell getprop ro.build.version.sdk | tr -d '\r')"
test "$api" = 30
"$adb" -s "$serial" shell wm size 768x1024
"$adb" -s "$serial" shell wm density 160
"$adb" -s "$serial" shell wm size
"$adb" -s "$serial" shell wm density
"$adb" -s "$serial" shell getprop ro.product.cpu.abilist
"$adb" -s "$serial" shell input keyevent 82
"$adb" -s "$serial" shell am start -W -a android.settings.SETTINGS | tee "$RUNNER_TEMP/start.txt"
grep -q 'Status: ok' "$RUNNER_TEMP/start.txt"
sleep 3
"$adb" -s "$serial" exec-out screencap -p >"$RUNNER_TEMP/screen.png"
python3 - "$RUNNER_TEMP/screen.png" <<'PY'
import struct, sys
from pathlib import Path
data = Path(sys.argv[1]).read_bytes()
assert data[:8] == b'\x89PNG\r\n\x1a\n'
assert data[12:16] == b'IHDR'
w,h = struct.unpack('>II',data[16:24])
assert sorted((w,h)) == [768,1024], (w,h)
assert len(data)>4096
print(f"PASS: Android 11 Settings launch and {w}x{h} framebuffer capture")
PY
printf '%s\n' '### Android 11 infrastructure' 'API 30 boot, Settings launch and framebuffer capture passed. No OEM application or physical device acceptance is implied.' >> "$GITHUB_STEP_SUMMARY"
if [ "${P555_TEST_OEM:-0}" = 1 ]; then
  bash ci/oem/run.sh
fi
if [ "${P555_TEST_NATIVE_HOME:-0}" = 1 ]; then
  test "${P555_TEST_OEM:-0}" = 0
  /usr/bin/python3 -u ci/native-home/probe.py
fi
if [ "${P555_TEST_RESOURCE_MATCH:-0}" = 1 ]; then
  test "${P555_TEST_OEM:-0}" = 0
  test "${P555_TEST_NATIVE_HOME:-0}" = 0
  /usr/bin/python3 -u release/resource_match.py --emulator --aapt2 "$sdk/build-tools/35.0.0/aapt2" --donors "$RUNNER_TEMP/p555-resource-audit" --report "$RUNNER_TEMP/p555-resource-audit/target-comparison.json"
fi
