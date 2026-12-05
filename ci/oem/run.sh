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
w="$(mktemp -d "$RUNNER_TEMP/oem-clock.XXXXXX")"
# No donor or candidate files are committed, cached, released or uploaded as artifacts.
finish(){ rc=$?; trap - EXIT; if [ "$rc" -ne 0 ]; then e logcat -b crash -d -t 250 || true; e logcat -d -t 300 -s AndroidRuntime AppWidgetServiceImpl || true; fi; rm -rf -- "$w"; exit "$rc"; }
trap finish EXIT
manager="$sdk/cmdline-tools/latest/bin/sdkmanager"
if [ ! -x "$manager" ]; then manager="$(command -v sdkmanager)"; fi
( set +o pipefail; yes | "$manager" "platforms;android-30" "build-tools;35.0.0" )
bt="$sdk/build-tools/35.0.0"
jar="$sdk/platforms/android-30/android.jar"
donor='https://dumps.tadiphone.dev/dumps/nothing/spacewar/plain/system_ext/priv-app/SearchLauncherQuickStep/SearchLauncherQuickStep.apk?h=qssi-user-12-SKQ1.211230.001-1657023912-release-keys'
curl --fail --location --retry 2 --max-time 180 --proto '=https' --proto-redir '=https' --output "$w/original.apk" "$donor"
echo "2600b08224d2877ccf2b09ac84bebb1ce02374956a2ff1748817f69761506a1e  $w/original.apk" | sha256sum -c -
mkdir -p "$w/bootstrap/classes" "$w/bootstrap/dex" "$w/host/classes" "$w/host/dex"
javac --release 8 -classpath "$jar" -d "$w/bootstrap/classes" ci/oem/Bootstrap.java
jar cf "$w/bootstrap.jar" -C "$w/bootstrap/classes" .
"$bt/d8" --min-api 30 --lib "$jar" --output "$w/bootstrap/dex" "$w/bootstrap.jar"
python3 ci/oem/build_candidate.py "$w/original.apk" "$w/bootstrap/dex/classes.dex" "$w/oem-before-bitmap.apk"
# Ubuntu Noble's packaged assembler/disassembler; no external executable from OEM.
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends libsmali-java=2.5.2.git2771eae-4
python3 ci/oem/limit_bitmap.py "$w/oem-before-bitmap.apk" "$w/oem-unsigned.apk"
javac --release 8 -classpath "$jar" -d "$w/host/classes" ci/oem/LabActivity.java
jar cf "$w/host.jar" -C "$w/host/classes" .
"$bt/d8" --min-api 30 --lib "$jar" --output "$w/host/dex" "$w/host.jar"
"$bt/aapt2" link -I "$jar" --manifest ci/oem/AndroidManifest.xml -o "$w/host-unsigned.apk"
python3 - "$w/host-unsigned.apk" "$w/host/dex/classes.dex" <<'PY'
import zipfile,sys
with zipfile.ZipFile(sys.argv[1],'a',compression=zipfile.ZIP_STORED) as z:z.write(sys.argv[2],'classes.dex')
PY
keytool -genkeypair -alias lab -keystore "$w/lab.p12" -storetype PKCS12 -storepass android -keypass android -keyalg RSA -keysize 2048 -validity 2 -dname 'CN=Ephemeral emulator test only'
for name in oem host;do
  "$bt/zipalign" -f 4 "$w/$name-unsigned.apk" "$w/$name-aligned.apk"
  "$bt/apksigner" sign --ks "$w/lab.p12" --ks-key-alias lab --ks-pass pass:android --key-pass pass:android --out "$w/$name.apk" "$w/$name-aligned.apk"
  "$bt/apksigner" verify --min-sdk-version 30 "$w/$name.apk"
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
phase config
phase initial
phase remove
e logcat -b crash -d > "$w/crashes"
if grep -Eq 'com\.nothing\.launcher|org\.p555\.clocklab' "$w/crashes";then cat "$w/crashes";exit 1;fi
e uninstall org.p555.clocklab
e uninstall com.nothing.launcher
echo "PASS: OEM initial configuration, actual widget bitmaps and minute changes, removal. RELEASE HOLD: further runtime, visual and device-specific gates." | tee -a "$GITHUB_STEP_SUMMARY"
