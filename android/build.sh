#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_DIR="${SCRIPT_DIR}"

EDITION="${EDITION:-owner}"
if [[ "${EDITION}" != "owner" && "${EDITION}" != "friend" ]]; then
  echo "ERROR: EDITION must be 'owner' or 'friend' (got '${EDITION}')." >&2
  exit 1
fi

MANIFEST_VER_CODE="$(grep -oE 'android:versionCode="[0-9]+"' "${PROJ_DIR}/AndroidManifest.xml" | head -n 1 | grep -oE '[0-9]+')"
MANIFEST_VER_NAME="$(grep -oE 'android:versionName="[^"]+"' "${PROJ_DIR}/AndroidManifest.xml" | head -n 1 | sed -E 's/android:versionName="([^"]+)"/\1/')"

VER_CODE="${VERSION_CODE:-${MANIFEST_VER_CODE:-7}}"
if [[ "${EDITION}" == "friend" ]]; then
  IS_FRIEND="true"
  BUILD_DIR="${PROJ_DIR}/build_friend"
  APK_FILENAME="AnimaCockpit_Friend.apk"
  VER_NAME="${VERSION_NAME:-${MANIFEST_VER_NAME:-1.0.6}-friend}"
  DEFAULT_URL="${DEFAULT_URL:-http://10.126.126.1:8199/anima-mobile}"
  DEFAULT_PORT="8199"
  PREF_KEY="friend_server_url"
  OFFLINE_TITLE='\u672a\u8fde\u4e0a Anima \u670d\u52a1'
  OFFLINE_HINT='\u8bf7\u786e\u8ba4\u624b\u673a\u7aef\u7ec4\u7f51\u5df2\u5f00\u542f\u8fde\u63a5\uff0c\u4e14\u4e3b\u673a\u7aef\u670d\u52a1\u5728\u7ebf\u3002'
  SETTINGS_TITLE='Anima \u670b\u53cb\u7248\u8fde\u63a5\u8bbe\u7f6e'
  SETTINGS_HINT='\u586b\u5165\u670b\u53cb\u4e13\u5c5e\u670d\u52a1\u5730\u5740\uff08\u7559\u7a7a\u4fdd\u5b58\u6062\u590d\u9ed8\u8ba4 '"${DEFAULT_URL}"'\uff09\uff1a'
else
  IS_FRIEND="false"
  BUILD_DIR="${PROJ_DIR}/build"
  APK_FILENAME="AnimaCockpit.apk"
  VER_NAME="${VERSION_NAME:-${MANIFEST_VER_NAME:-1.0.6}}"
  DEFAULT_URL="${DEFAULT_URL:-http://192.168.1.100:8188/anima-mobile}"
  DEFAULT_PORT="8188"
  PREF_KEY="server_url"
  OFFLINE_TITLE='\u672a\u8fde\u4e0a ComfyUI'
  OFFLINE_HINT='\u8bf7\u786e\u8ba4\u7535\u8111\u7aef ComfyUI \u5df2\u542f\u52a8\u4e14\u5f00\u542f\u5c40\u57df\u7f51\u76d1\u542c\uff08--listen\uff09\uff0c\u624b\u673a\u4e0e\u7535\u8111\u5728\u540c\u4e00 Wi-Fi \u4e0b\u3002'
  SETTINGS_TITLE='Anima \u9a7e\u9a76\u8231\u8fde\u63a5\u8bbe\u7f6e'
  SETTINGS_HINT='\u586b\u5165\u7535\u8111\u5c40\u57df\u7f51 IP \u6216\u5b8c\u6574\u5730\u5740\uff08\u5982 192.168.1.100 \u6216 http://192.168.1.100:8188/anima-mobile\uff09\uff1a'
fi

GEN_DIR="${BUILD_DIR}/gen"
CLASSES_DIR="${BUILD_DIR}/classes"
DEX_DIR="${BUILD_DIR}/dex"

ANDROID_SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [[ -z "${ANDROID_SDK}" || ! -d "${ANDROID_SDK}" ]]; then
  echo "ERROR: ANDROID_HOME or ANDROID_SDK_ROOT is not set." >&2
  exit 1
fi

BUILD_TOOLS_VER="${ANDROID_BUILD_TOOLS_VERSION:-}"
if [[ -z "${BUILD_TOOLS_VER}" ]]; then
  if [[ -d "${ANDROID_SDK}/build-tools/34.0.0" ]]; then
    BUILD_TOOLS_VER="34.0.0"
  else
    BUILD_TOOLS_VER="$(ls -1 "${ANDROID_SDK}/build-tools" | sort -V | tail -n 1)"
  fi
fi

COMPILE_SDK="${ANDROID_COMPILE_SDK:-34}"
BT_DIR="${ANDROID_SDK}/build-tools/${BUILD_TOOLS_VER}"
PLATFORM_JAR="${ANDROID_SDK}/platforms/android-${COMPILE_SDK}/android.jar"

if [[ ! -f "${PLATFORM_JAR}" ]]; then
  PLATFORM_JAR="$(ls -1 "${ANDROID_SDK}"/platforms/android-*/android.jar | sort -V | tail -n 1)"
fi

echo "Building edition: ${EDITION} (${VER_NAME}, code ${VER_CODE})"
echo "Using Android SDK: ${ANDROID_SDK}"
echo "Using Build Tools: ${BT_DIR}"
echo "Using Platform JAR: ${PLATFORM_JAR}"

rm -rf "${BUILD_DIR}"
mkdir -p "${GEN_DIR}/com/anima/cockpit" "${CLASSES_DIR}" "${DEX_DIR}"

MANIFEST_OUT="${BUILD_DIR}/AndroidManifest.xml"
python3 - "${PROJ_DIR}/AndroidManifest.xml" "${MANIFEST_OUT}" "${VER_CODE}" "${VER_NAME}" <<'PY'
import re, sys
src, dst, vcode, vname = sys.argv[1:5]
txt = open(src, "r", encoding="utf-8").read()
txt = re.sub(r'android:versionCode="[^"]*"', f'android:versionCode="{vcode}"', txt)
txt = re.sub(r'android:versionName="[^"]*"', f'android:versionName="{vname}"', txt)
open(dst, "w", encoding="utf-8", newline="\n").write(txt)
PY

cat > "${GEN_DIR}/com/anima/cockpit/BuildFlavor.java" <<EOF
package com.anima.cockpit;

final class BuildFlavor {
    static final boolean IS_FRIEND_EDITION = ${IS_FRIEND};
    static final String VERSION_NAME = "${VER_NAME}";
    static final String DEFAULT_URL = "${DEFAULT_URL}";
    static final int DEFAULT_PORT = ${DEFAULT_PORT};
    static final String PREF_KEY_SERVER_URL = "${PREF_KEY}";
    static final String OFFLINE_TITLE = "${OFFLINE_TITLE}";
    static final String OFFLINE_HINT = "${OFFLINE_HINT}";
    static final String SETTINGS_TITLE = "${SETTINGS_TITLE}";
    static final String SETTINGS_HINT = "${SETTINGS_HINT}";
}
EOF

echo "[1/6] Compiling resources with aapt2 (${EDITION})..."
"${BT_DIR}/aapt2" compile --dir "${PROJ_DIR}/res" -o "${BUILD_DIR}/res.zip"

echo "[2/6] Linking APK & generating R.java..."
"${BT_DIR}/aapt2" link \
  -I "${PLATFORM_JAR}" \
  --manifest "${MANIFEST_OUT}" \
  --java "${GEN_DIR}" \
  --min-sdk-version 24 \
  --target-sdk-version 34 \
  -o "${BUILD_DIR}/unaligned.apk" \
  "${BUILD_DIR}/res.zip"

echo "[3/6] Compiling Java sources..."
mapfile -t JAVA_FILES < <(find "${PROJ_DIR}/src" "${GEN_DIR}" -name '*.java')
javac -encoding UTF-8 -source 1.8 -target 1.8 -Xlint:-deprecation \
  -classpath "${PLATFORM_JAR}" \
  -d "${CLASSES_DIR}" \
  "${JAVA_FILES[@]}"

echo "[4/6] Converting bytecode to classes.dex via d8..."
mapfile -t CLASS_FILES < <(find "${CLASSES_DIR}" -name '*.class')
"${BT_DIR}/d8" --release --min-api 24 --lib "${PLATFORM_JAR}" --output "${DEX_DIR}" "${CLASS_FILES[@]}"

echo "[5/6] Packing classes.dex and aligning APK..."
python3 - "${BUILD_DIR}/unaligned.apk" "${DEX_DIR}/classes.dex" <<'PY'
import sys, zipfile
apk_path, dex_path = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(apk_path, "a") as zf:
    zf.write(dex_path, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)
PY

"${BT_DIR}/zipalign" -p -f 4 "${BUILD_DIR}/unaligned.apk" "${BUILD_DIR}/aligned.apk"

echo "[6/6] Signing APK..."
KEYSTORE_PATH="${ANDROID_KEYSTORE_PATH:-${BUILD_DIR}/ephemeral-debug.jks}"
KEY_ALIAS="${ANDROID_KEY_ALIAS:-anima}"
STORE_PASS="${ANDROID_STORE_PASS:-animadebugpass}"
KEY_PASS="${ANDROID_KEY_PASS:-${STORE_PASS}}"

if [[ ! -f "${KEYSTORE_PATH}" ]]; then
  echo "No release keystore provided; generating ephemeral signing keystore..."
  keytool -genkeypair -v \
    -keystore "${KEYSTORE_PATH}" \
    -alias "${KEY_ALIAS}" \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass "${STORE_PASS}" -keypass "${KEY_PASS}" \
    -dname "CN=AnimaCockpit, O=Anima, C=CN" >/dev/null 2>&1
fi

OUT_APK="${OUTPUT_APK_PATH:-${BUILD_DIR}/${APK_FILENAME}}"
"${BT_DIR}/apksigner" sign \
  --v1-signing-enabled true \
  --v2-signing-enabled true \
  --v3-signing-enabled true \
  --ks "${KEYSTORE_PATH}" \
  --ks-key-alias "${KEY_ALIAS}" \
  --ks-pass "pass:${STORE_PASS}" \
  --key-pass "pass:${KEY_PASS}" \
  --out "${OUT_APK}" \
  "${BUILD_DIR}/aligned.apk"

"${BT_DIR}/zipalign" -c -v 4 "${OUT_APK}" | tail -n 3
"${BT_DIR}/apksigner" verify --verbose "${OUT_APK}"

SIZE_BYTES="$(wc -c < "${OUT_APK}")"
echo "BUILD_SUCCESS (${EDITION}): ${OUT_APK} (${SIZE_BYTES} bytes)"
