#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT/app"

if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
  echo "Node.js/npm install karein (Node 20+ recommended)."
  read -r -p "Enter dabayein..."
  exit 1
fi
if [ -z "${ANDROID_HOME:-}" ] && [ -z "${ANDROID_SDK_ROOT:-}" ]; then
  echo "Android SDK environment variable set nahi hai."
  echo "Android Studio install/open karein, SDK install karein, phir dobara run karein."
  read -r -p "Enter dabayein..."
  exit 1
fi

echo "[1/4] Installing app dependencies..."
npm ci
echo "[2/4] Detecting this Mac's LAN IP and syncing Android web assets..."
npm run sync
echo "[3/4] Building debug APK..."
cd android
./gradlew assembleDebug
cd "$ROOT"
mkdir -p dist
cp app/android/app/build/outputs/apk/debug/app-debug.apk dist/MufasaSignals-v1.7.0-standalone-debug.apk
echo "[4/4] Done: $ROOT/dist/MufasaSignals-v1.7.0-standalone-debug.apk"
open dist 2>/dev/null || true
