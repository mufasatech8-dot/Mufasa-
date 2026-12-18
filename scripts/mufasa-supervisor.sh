#!/bin/zsh
# Mufasa auto-start supervisor — launchd se login par chalta hai.
# Har minute check karta hai ke bot / API / UI / caffeinate zinda hain;
# jo missing ho use dobara start karta hai.
# Disable:  touch ~/.mufasa/autostart.disabled
# Enable:   rm ~/.mufasa/autostart.disabled

ROOT=/Users/abc/Documents/Qoder/2026-11-05/7e71aa20
LOCK="$HOME/.mufasa/autostart.disabled"
cd "$ROOT" || exit 1
mkdir -p logs

env_files() {
  for ENV_FILE in "$HOME/.mufasa/telegram.env" "$HOME/.mufasa/live.env" \
                  "$HOME/.mufasa/api.env"; do
    if [ -f "$ENV_FILE" ]; then
      set -a
      source "$ENV_FILE"
      set +a
    fi
  done
}

alive() {
  pgrep -f "$1" >/dev/null 2>&1
}

while true; do
  if [ ! -f "$LOCK" ]; then
    env_files
    alive "signal_engine bot" || \
      nohup python3 -m signal_engine bot >> logs/bot.log 2>&1 &
    alive "signal_engine serve --host 0.0.0.0" || \
      nohup python3 -m signal_engine serve --host 0.0.0.0 >> logs/serve.log 2>&1 &
    alive "serve_web.py 8788" || \
      nohup python3 "$ROOT/app/serve_web.py" 8788 >> "$ROOT/logs/web.log" 2>&1 &
    pgrep -f "caffeinate -dimsu" >/dev/null 2>&1 || \
      nohup caffeinate -dimsu >/dev/null 2>&1 &
  fi
  sleep 60
done
