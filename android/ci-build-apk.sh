#!/usr/bin/env bash
# Builds and signs dist/VidGrab-<version>-android.apk on a Linux runner, the same APK
# build-apk.ps1 makes on a PC. The signing key comes in $ANDROID_SIGNING: the block of text
# android/github-key.ps1 copies (storePassword=, keyAlias=, keyPassword=, keystore=<base64>).
# Before the APK can be published it is checked: its signing certificate must be
# $EXPECT_CERT_SHA256 (installed copies only take updates signed with the same key) and its
# version must be the app's. The key is written to a private folder and removed afterwards.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${ANDROID_SIGNING:?no signing key given}"
: "${EXPECT_CERT_SHA256:?no expected certificate given}"
: "${ANDROID_HOME:?no Android SDK}"

keydir="$HOME/VidGrab-build"           # where android/app/build.gradle.kts looks off Windows
trap 'rm -rf "$keydir"' EXIT
mkdir -p "$keydir"
chmod 700 "$keydir"
python3 -I - "$keydir" <<'PY'
import base64, os, sys
d = sys.argv[1]
f = {}
for line in os.environ["ANDROID_SIGNING"].splitlines():
    k, sep, v = line.strip().partition("=")
    if sep:
        f[k.strip()] = v.strip()
missing = [k for k in ("storePassword", "keyAlias", "keyPassword", "keystore") if not f.get(k)]
if missing:
    sys.exit("ANDROID_SIGNING is missing: " + ", ".join(missing))
store = os.path.join(d, "android-release.jks")
with open(store, "wb") as out:
    out.write(base64.b64decode(f["keystore"], validate=True))
with open(os.path.join(d, "android-signing.properties"), "w") as out:
    out.write("storeFile=%s\nstorePassword=%s\nkeyAlias=%s\nkeyPassword=%s\n"
              % (store, f["storePassword"], f["keyAlias"], f["keyPassword"]))
PY

version=$(python3 -I -c 'import re,sys; print(re.search(r"APP_VERSION\s*=\s*\"([^\"]+)\"", open(sys.argv[1]).read()).group(1))' vidgrab/__init__.py)
# Maven Central sometimes answers a busy runner with 429 Too Many Requests: wait and try again
# (Gradle keeps what it already downloaded, so a retry only fetches what is still missing).
chmod +x android/gradlew
for try in 1 2 3 4; do
    if (cd android && ./gradlew :app:assembleRelease --no-daemon --console=plain); then break; fi
    if [ "$try" = 4 ]; then echo "::error::The phone app did not build"; exit 1; fi
    echo "Build attempt $try failed; trying again in $((try * 45)) s"
    sleep $((try * 45))
done

mkdir -p dist
apk="dist/VidGrab-$version-android.apk"
cp android/app/build/outputs/apk/release/app-release.apk "$apk"

bt=$(ls -d "$ANDROID_HOME"/build-tools/* | sort -V | tail -1)
certs=$("$bt/apksigner" verify --print-certs "$apk")
# apksigner names signers "Signer #1" or, when it splits them by Android version,
# "Signer (minSdkVersion=..., maxSdkVersion=...)": every one must be the expected certificate.
printf '%s\n' "$certs" | grep -i 'certificate SHA-256 digest' || true
digests=$(printf '%s\n' "$certs" | sed -n 's/.*certificate SHA-256 digest: *\([0-9a-f]*\).*/\1/p' | sort -u)
cert=$(printf '%s\n' "$digests" | head -1)
if [ -z "$cert" ] || [ "$digests" != "$EXPECT_CERT_SHA256" ]; then
    printf '%s\n' "$certs" | head -20
    echo "::error::The APK is signed with $cert, not the expected key $EXPECT_CERT_SHA256. Phones would refuse it as an update."
    exit 1
fi
name=$("$bt/aapt2" dump badging "$apk" | sed -n "s/.*versionName='\([^']*\)'.*/\1/p" | head -1)
if [ "$name" != "$version" ]; then
    echo "::error::The APK says it is $name, not $version"
    exit 1
fi
echo "Built $apk (version $name, signed with $cert)"
sha256sum "$apk"
