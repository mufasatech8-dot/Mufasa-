#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON_BIN:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "Python 3 nahi mila. Python 3.10+ install karein."
  read -r -p "Enter dabayein..."
  exit 1
fi

echo "Starting MUFASA API on port 8765..."
"$PYTHON_BIN" -m signal_engine serve --host 0.0.0.0 --port 8765 &
API_PID=$!

echo "Starting MUFASA web dashboard on port 8788..."
"$PYTHON_BIN" app/serve_web.py 8788 &
WEB_PID=$!

cleanup() {
  kill "$API_PID" "$WEB_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

sleep 2
echo ""
echo "MUFASA Web: http://127.0.0.1:8788"
echo "API Health: http://127.0.0.1:8765/health"
LAN_IP="$(ipconfig getifaddr en0 2>/dev/null || true)"
if [ -n "$LAN_IP" ]; then
  echo "Phone on same Wi-Fi: http://${LAN_IP}:8788"
  echo "APK API server address: http://${LAN_IP}:8765"
fi
open "http://127.0.0.1:8788" 2>/dev/null || true
echo ""
echo "Stop karne ke liye is Terminal window mein Ctrl+C dabayein."
wait
