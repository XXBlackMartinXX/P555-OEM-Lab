#!/usr/bin/env bash
# Only callable inside the dedicated ephemeral hosted emulator job.
set -euo pipefail
test "$GITHUB_ACTIONS" = true
test "$RUNNER_ENVIRONMENT" = github-hosted
serial=emulator-5554
sdk="$ANDROID_HOME"
adb="$sdk/platform-tools/adb"
e(){ "$adb" -s "$serial" "$@"; }
test "$(e shell getprop ro.build.version.sdk | tr -d '\r')" = 30
test "$(e shell getprop ro.kernel.qemu | tr -d '\r')" = 1
test "$(e shell getprop sys.boot_completed | tr -d '\r')" = 1
w="$RUNNER_TEMP/p555-oem-qualified"
test -d "$w"
# No donor or candidate files are committed, cached, released or uploaded as artifacts.
finish(){ rc=$?; trap - EXIT; if [ "$rc" -ne 0 ]; then e logcat -b crash -d -t 250 || true; e logcat -d -t 300 -s AndroidRuntime AppWidgetServiceImpl || true; fi; rm -rf -- "$w"; exit "$rc"; }
trap finish EXIT
test -f "$w/prepared.sha256"
(cd "$w"; sha256sum -c prepared.sha256)
for name in oem host;do
  e install "$w/$name.apk"
done
e shell appwidget grantbind --package org.p555.clocklab --user 0
e shell cmd uimode night no
e shell wm dismiss-keyguard
e logcat -c
phase(){
 local name="$1" token status clicked=0
 token="$(python3 -c 'import uuid;print(uuid.uuid4().hex)')"
 e shell am force-stop org.p555.clocklab
 e shell am start -W -n org.p555.clocklab/.LabActivity --es phase "$name" --es token "$token" | tee "$w/start"
 grep -q 'Status: ok' "$w/start"
 for i in $(seq 1 100);do
  status="$(e shell run-as org.p555.clocklab cat files/status.txt 2>/dev/null | tr -d '\r' || true)"
  if grep -Fxq "TOKEN=$token" <<<"$status" && grep -Fxq "PHASE=$name" <<<"$status";then
   if grep -Fxq 'RESULT=FAIL' <<<"$status";then printf '%s\n' "$status";return 1;fi
   if [ "$name" = config ] && [ "$clicked" = 0 ] && grep -Fxq 'RESULT=CONFIGURE' <<<"$status";then
    if e shell dumpsys window | grep -E 'mCurrentFocus.*com\.nothing\.launcher/.*DigitalClockConfigureActivity' > /dev/null; then
     e shell uiautomator dump /data/local/tmp/p555-clock.xml >/dev/null || true
     e shell cat /data/local/tmp/p555-clock.xml > "$w/ui.xml" || true
     if xy="$(python3 - "$w/ui.xml" <<'PY'
import re,sys,xml.etree.ElementTree as E
nodes=list(E.parse(sys.argv[1]).iter('node'))
title=[n for n in nodes if n.get('package')=='com.nothing.launcher' and n.get('text','').upper()=='CHOOSE A CLOCK STYLE']
choice=[n for n in nodes if n.get('package')=='com.nothing.launcher' and n.get('resource-id')=='com.nothing.launcher:id/style1' and n.get('clickable')=='true' and n.get('enabled')=='true']
assert len(title)==len(choice)==1
x,y,r,b=map(int,re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]',choice[0].get('bounds','')).groups())
assert 0<=x<r<=768 and 0<=y<b<=1024
print((x+r)//2,(y+b)//2)
PY
)";then read -r x y <<<"$xy";e shell input tap "$x" "$y";clicked=1;fi
    fi
   fi
   if grep -Fxq 'RESULT=PASS' <<<"$status";then
    if [ "$name" = config ];then test "$clicked" = 1;fi
    printf '%s\n' "$status";echo "PASS: $name";return 0
   fi
  fi
  sleep 2
 done
 printf 'FAIL: phase %s timed out\n%s\n' "$name" "$status"
 return 1
}
# Screenshot evidence is ephemeral; only dimensions and hashes leave the runner.
# It proves that a real framebuffer was captured, not human visual acceptance.
capture(){
 local name="$1" expected_w="$2" expected_h="$3"
 e exec-out screencap -p > "$w/$name.png"
 python3 - "$w/$name.png" "$expected_w" "$expected_h" <<'PY'
import hashlib,struct,sys
from pathlib import Path
data=Path(sys.argv[1]).read_bytes()
assert data[:8]==b'\x89PNG\r\n\x1a\n' and data[12:16]==b'IHDR'
dims=struct.unpack('>II',data[16:24])
assert dims==tuple(map(int,sys.argv[2:])),dims
assert len(data)>4096
print("PASS: ephemeral framebuffer",dims,"sha256="+hashlib.sha256(data).hexdigest())
PY
}
check_power(){
 local wanted="$1"
 for i in $(seq 1 30);do
  e shell dumpsys power > "$w/power"
  if [ "$wanted" = off ];then
   if grep -Eq 'mWakefulness=(Asleep|Dozing)' "$w/power" &&
      grep -Eq 'Display Power: state=OFF' "$w/power";then return 0;fi
  else
   if grep -Eq 'mWakefulness=Awake' "$w/power" &&
      grep -Eq 'Display Power: state=ON' "$w/power";then return 0;fi
  fi
  sleep 1
 done
 echo "FAIL: could not confirm emulator power state $wanted"; return 1
}
check_environment(){
 test "$(e shell getprop ro.build.version.sdk | tr -d '\r')" = 30
 test "$(e shell getprop ro.kernel.qemu | tr -d '\r')" = 1
 test "$(e shell getprop sys.boot_completed | tr -d '\r')" = 1
}
# API 30 does not expose the newer wm user-rotation command.
# Use the framework's own system settings in this disposable emulator.
set_rotation(){
 local wanted="$1" width height
 case "$wanted" in
  0) width=768; height=1024 ;;
  1) width=1024; height=768 ;;
  *) echo "FAIL: unsupported test rotation";return 1 ;;
 esac
 check_environment
 e shell settings put system accelerometer_rotation 0
 e shell settings put system user_rotation "$wanted"
 test "$(e shell settings get system accelerometer_rotation | tr -d '\r')" = 0
 test "$(e shell settings get system user_rotation | tr -d '\r')" = "$wanted"
 # Settings persistence alone does not establish a real rotation. Wait for
 # the physical framebuffer dimensions; the activity also validates its own
 # Configuration and widget geometry before accepting the next phase.
 for i in $(seq 1 30);do
  e exec-out screencap -p > "$w/rotation-probe.png"
  if python3 - "$w/rotation-probe.png" "$width" "$height" <<'PY'
import struct,sys
from pathlib import Path
data=Path(sys.argv[1]).read_bytes()
ok=(len(data)>4096 and data[:8]==b'\x89PNG\r\n\x1a\n' and
    data[12:16]==b'IHDR' and struct.unpack('>II',data[16:24])==tuple(map(int,sys.argv[2:])))
sys.exit(0 if ok else 1)
PY
  then
   echo "PASS: verified emulator rotation $wanted ($width x $height)"
   return 0
  fi
  sleep 1
 done
 echo "FAIL: rotation settings applied but framebuffer did not reach $width x $height"
 e shell dumpsys window displays | grep -E 'mRotation=|mCurrentAppOrientation=|mDisplayRotation=' || true
 return 1
}
check_crashes(){
 e logcat -b crash -d > "$w/crashes"
 if grep -Eq 'com\.nothing\.launcher|org\.p555\.clocklab' "$w/crashes";then
  cat "$w/crashes";return 1
 fi
}
# Retain the accepted initial test, then exercise persisted bindings with
# different host geometry, configuration, display state and a real guest reboot.
phase config
phase initial
capture initial 768 1024
phase compact
capture compact 768 1024
e shell cmd uimode night yes
sleep 3
phase night
capture night 768 1024
e shell cmd uimode night no
set_rotation 1
phase landscape
capture landscape 1024 768
set_rotation 0
e shell input keyevent 3
e shell input keyevent 223
check_power off
sleep 65
check_power off
e shell input keyevent 224
e shell wm dismiss-keyguard
check_power on
phase wake
capture wake 768 1024
check_crashes
echo "PASS: OEM widgets render and tick after resize, night mode, rotation and display sleep/wake" | tee -a "$GITHUB_STEP_SUMMARY"
# Only the already-verified ephemeral QEMU guest may be rebooted.
check_environment
before_uptime="$(e shell cat /proc/uptime | tr -d '\r' | awk '{print $1}')"
e reboot
timeout 180 "$adb" -s "$serial" wait-for-device
booted=0
for i in $(seq 1 150);do
 ready="$(timeout 5 "$adb" -s "$serial" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
 if [ "$ready" = 1 ];then
  after_uptime="$(e shell cat /proc/uptime | tr -d '\r' | awk '{print $1}')"
  if python3 -c 'import sys; assert float(sys.argv[2])+30<float(sys.argv[1])' "$before_uptime" "$after_uptime";then
   booted=1;break
  fi
 fi
 sleep 2
done
test "$booted" = 1
check_environment
e shell input keyevent 224
e shell wm dismiss-keyguard
e shell cmd uimode night no
set_rotation 0
phase reboot
capture reboot 768 1024
phase remove
check_crashes
e uninstall org.p555.clocklab
e uninstall com.nothing.launcher
echo "PASS: existing bindings, actual OEM bitmaps and minute changes survive guest reboot; removal passed. RELEASE HOLD: native launcher, visual and physical-device gates." | tee -a "$GITHUB_STEP_SUMMARY"
