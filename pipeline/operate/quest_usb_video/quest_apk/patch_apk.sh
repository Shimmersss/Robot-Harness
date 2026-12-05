#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "usage: $0 <original.apk> <output.apk>" >&2
  exit 2
fi

ORIG=$1
OUT=$2
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d "${TMPDIR:-/tmp}/kuavo-haptic.XXXXXX")
APKTOOL=${APKTOOL:-apktool}
ZIPALIGN=${ZIPALIGN:-zipalign}
APKSIGNER=${APKSIGNER:-apksigner}
KEYSTORE=${KEYSTORE:-$HOME/.android/debug.keystore}
KEYPASS=${KEYPASS:-android}

cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

if [[ ! -f "$KEYSTORE" ]]; then
  mkdir -p "$(dirname "$KEYSTORE")"
  keytool -genkeypair -keystore "$KEYSTORE" -alias androiddebugkey \
    -storepass "$KEYPASS" -keypass "$KEYPASS" \
    -dname "CN=Android Debug,O=Android,C=US" -keyalg RSA -keysize 2048 -validity 10000
fi

"$APKTOOL" d -f "$ORIG" -o "$WORK/apk"
cp "$HERE/libs/arm64-v8a/libhapticbridge.so" "$WORK/apk/lib/arm64-v8a/libhapticbridge.so"

python3 - "$WORK/apk" <<'PY'
import pathlib, sys
root = pathlib.Path(sys.argv[1])

manifest = root / "AndroidManifest.xml"
s = manifest.read_text()
needle = '<uses-permission android:name="android.permission.INTERNET"/>'
if 'android.permission.VIBRATE' not in s:
    s = s.replace(needle, needle + '\n    <uses-permission android:name="android.permission.VIBRATE"/>', 1)
manifest.write_text(s)

smali = root / "smali/com/unity3d/player/UnityPlayerActivity.smali"
s = smali.read_text()
needle = '    invoke-virtual {p0}, Lcom/unity3d/player/UnityPlayer;->requestFocus()Z\n\n    return-void'
repl = ('    invoke-virtual {p0}, Lcom/unity3d/player/UnityPlayer;->requestFocus()Z\n\n'
        '    const-string v0, "hapticbridge"\n\n'
        '    invoke-static {v0}, Ljava/lang/System;->loadLibrary(Ljava/lang/String;)V\n\n'
        '    return-void')
if 'hapticbridge' not in s:
    if needle not in s:
        raise SystemExit('onCreate anchor not found in UnityPlayerActivity.smali')
    s = s.replace(needle, repl, 1)
smali.write_text(s)
PY

"$APKTOOL" b "$WORK/apk" -o "$WORK/unsigned.apk"
"$ZIPALIGN" -f -p 4 "$WORK/unsigned.apk" "$WORK/aligned.apk"
"$APKSIGNER" sign --ks "$KEYSTORE" --ks-pass "pass:$KEYPASS" \
  --key-pass "pass:$KEYPASS" --out "$OUT" "$WORK/aligned.apk"

echo "signed APK: $OUT"
