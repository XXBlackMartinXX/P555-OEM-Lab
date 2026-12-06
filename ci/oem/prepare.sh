#!/usr/bin/env bash
# Ephemeral build qualification before allocating the Android emulator.
set -euo pipefail
test "$GITHUB_ACTIONS" = true
test "$RUNNER_ENVIRONMENT" = github-hosted
sdk="$ANDROID_HOME"
w="$RUNNER_TEMP/p555-oem-qualified"
mkdir -m 700 "$w"
finish(){ rc=$?; trap - EXIT; if [ "$rc" -ne 0 ]; then rm -rf -- "$w"; fi; exit "$rc"; }
trap finish EXIT
manager="$sdk/cmdline-tools/latest/bin/sdkmanager"
if [ ! -x "$manager" ]; then manager="$(command -v sdkmanager)"; fi
( set +o pipefail; yes | "$manager" --licenses >/dev/null; yes | "$manager" "platforms;android-30" "build-tools;35.0.0" )
bt="$sdk/build-tools/35.0.0"
jar="$sdk/platforms/android-30/android.jar"
# Preflight fetched the exact donor before allocating an emulator.
test -n "$P555_DONOR"
test -f "$P555_DONOR"
cp -- "$P555_DONOR" "$w/original.apk"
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
done
(cd "$w"; sha256sum oem.apk host.apk > prepared.sha256)
echo "PASS: ephemeral signed test APKs qualified before emulator allocation"
