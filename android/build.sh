#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJ_DIR="${SCRIPT_DIR}"
BUILD_DIR="${PROJ_DIR}/build"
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

echo "Using Android SDK: ${ANDROID_SDK}"
echo "Using Build Tools: ${BT_DIR}"
echo "Using Platform JAR: ${PLATFORM_JAR}"

rm -rf "${BUILD_DIR}"
mkdir -p "${GEN_DIR}" "${CLASSES_DIR}" "${DEX_DIR}"

echo "[1/6] Compiling resources with aapt2..."
"${BT_DIR}/aapt2" compile --dir "${PROJ_DIR}/res" -o "${BUILD_DIR}/res.zip"

echo "[2/6] Linking APK & generating R.java..."
"${BT_DIR}/aapt2" link \
  -I "${PLATFORM_JAR}" \
  --manifest "${PROJ_DIR}/AndroidManifest.xml" \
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

OUT_APK="${OUTPUT_APK_PATH:-${BUILD_DIR}/AnimaCockpit.apk}"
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
echo "BUILD_SUCCESS: ${OUT_APK} (${SIZE_BYTES} bytes)"
